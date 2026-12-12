import java.io.*;
import java.net.*;
import javax.net.ssl.*;

// Built locally by ADM for an assigned emulator without curl. No installed APK.
public final class AdmTransfer {
    public static void main(String[] args) {
        int code = 0, status = 0, count = 0;
        long start = System.nanoTime();
        try {
            boolean upload = args[0].equals("upload");
            URL url = new URL(args[1]);
            HttpsURLConnection c = (HttpsURLConnection) url.openConnection();
            c.setConnectTimeout(6000);
            c.setReadTimeout(6000);
            c.setInstanceFollowRedirects(false);
            c.setUseCaches(false);
            c.setRequestProperty("Accept-Encoding", "identity");
            byte[] block = new byte[8192];
            if (upload) {
                c.setRequestMethod("POST");
                c.setDoOutput(true);
                c.setFixedLengthStreamingMode(1000000);
                try (OutputStream out = c.getOutputStream()) {
                    while (count < 1000000) {
                        int n = Math.min(block.length, 1000000-count);
                        out.write(block, 0, n);
                        count += n;
                    }
                }
            }
            status = c.getResponseCode();
            if (!upload && status >= 200 && status < 300) {
                try (InputStream in = c.getInputStream()) {
                    int n;
                    while ((n = in.read(block, 0, Math.min(block.length,1000001-count))) > 0) {
                        count += n;
                        if (count > 1000000) { code = 63; break; }
                    }
                }
            }
            c.disconnect();
        } catch (UnknownHostException e) { code = 6; }
          catch (ConnectException e) { code = 7; }
          catch (SSLException e) { code = 35; }
          catch (SocketTimeoutException e) { code = 28; }
          catch (Exception e) { code = 1; }
        System.out.printf(java.util.Locale.US,"%03d %d 0 0 0 0 %.6f %d%n",
                status, count, (System.nanoTime()-start)/1e9, code);
    }
}
