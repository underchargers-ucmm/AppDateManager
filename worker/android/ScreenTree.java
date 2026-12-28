import android.app.UiAutomation;
import android.graphics.Rect;
import android.view.accessibility.AccessibilityNodeInfo;

/**
 * Prints what is on the screen, like "uiautomator dump", for screens that never rest: a clock or a countdown changes every second and that command then gives up.
 * It reads twice and answers only when the same fields are there both times, so a screen that is just changing to another is not taken for either.
 * Build: scripts/build-screen-tree.sh. ADM runs it on the test device as the shell user, and it changes nothing there.
 */
public class ScreenTree {
    static StringBuilder shape, xml;

    static String safe(CharSequence value) {
        StringBuilder out = new StringBuilder();
        for (int i = 0; value != null && i < value.length(); i++) {
            char c = value.charAt(i);
            if (c == '&' || c == '<' || c == '>' || c == '"' || c == '\n' || c == '\t') out.append("&#").append((int) c).append(';');
            else if (c >= ' ' && c < 0xFFFE) out.append(c);
            else out.append('?');
        }
        return out.toString();
    }

    static void read(AccessibilityNodeInfo node, int depth) {
        if (node == null || !node.isVisibleToUser()) return;
        if (depth > 200) throw new IllegalStateException("too deep");
        Rect box = new Rect();
        node.getBoundsInScreen(box);
        shape.append(node.getClassName()).append('|').append(node.getViewIdResourceName()).append('|').append(node.isPassword()).append('\n');
        xml.append("<node text=\"").append(safe(node.getText())).append("\" resource-id=\"").append(safe(node.getViewIdResourceName()))
           .append("\" class=\"").append(safe(node.getClassName())).append("\" package=\"").append(safe(node.getPackageName()))
           .append("\" content-desc=\"").append(safe(node.getContentDescription())).append("\" focused=\"").append(node.isFocused())
           .append("\" password=\"").append(node.isPassword()).append("\" bounds=\"").append(box.toShortString()).append("\">");
        for (int i = 0; i < node.getChildCount(); i++) read(node.getChild(i), depth + 1);
        xml.append("</node>");
    }

    static String look(UiAutomation ui) {
        try {
            ui.clearCache();
        } catch (NoSuchMethodError before14) {
            ui.setServiceInfo(ui.getServiceInfo());  // Clears it too.
        }
        shape = new StringBuilder();
        xml = new StringBuilder("<?xml version=\"1.0\" encoding=\"UTF-8\"?><hierarchy>");
        read(ui.getRootInActiveWindow(), 0);
        xml.append("</hierarchy>");
        return shape.toString();
    }

    public static void main(String[] args) throws Exception {
        Class<?> type = Class.forName("com.android.uiautomator.core.UiAutomationShellWrapper");
        Object shell = type.getConstructor().newInstance();
        type.getMethod("connect").invoke(shell);
        int code = 3;  // Moving.
        try {
            UiAutomation ui = (UiAutomation) type.getMethod("getUiAutomation").invoke(shell);
            String before = look(ui);
            for (int i = 0; i < 8; i++) {
                Thread.sleep(250);
                String now = look(ui);
                if (!now.isEmpty() && now.equals(before)) {
                    java.io.PrintStream out = new java.io.PrintStream(System.out, true, "UTF-8");
                    out.print(xml);
                    out.flush();
                    code = 0;
                    break;
                }
                before = now;
            }
        } finally {
            type.getMethod("disconnect").invoke(shell);
        }
        if (code == 3) System.out.println("MOVING");
        System.exit(code);
    }
}
