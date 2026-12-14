"""Small, bounded probes for authorized Android emulators."""
import json
import re
import shlex
import time

from adm_store import ROOT, integer

NETWORKS = {"edge": ("edge", "edge"), "3g": ("umts", "umts"), "lte": ("lte", "none"),
            "full": ("full", "none"), "wifi": ("20000:50000", "5:15"),
            "5g": ("50000:150000", "10:30"), "slow": ("64:128", "500:800"),
            "unstable": ("256:1024", "50:1500")}
FIELDS = {"gsm_signal": ("asu",), "display_layout": ("orientation","cutout"), "display_insets": (),
          "intermittent": ("cycles","offline_seconds","online_seconds"),
          "jitter": ("latency","variation"), "upload_test": (), "ping_test": (),
          "runtime_start": (), "display_state": (), "display_reset": (), "display_profile": ("profile",),
          "display_custom": ("width", "height", "dpi"), "font_scale": ("percent",),
          "network_state": (), "network_custom": ("up", "down", "minimum", "maximum"),
          "runtime_watch": ("seconds",), "speed_test": (), "backend_test": ()}


def profile(name, width, height, dpi, source):
    brand, model = name.split(" ", 1)
    return dict(manufacturer=brand, model=model, platform="iOS" if brand == "Apple" else "Android",
                width=width, height=height, dpi=dpi, density_source="Approximate Android QA override",
                aspect=round(height / width, 3), orientations=["portrait", "landscape"],
                cutout=None, logical_viewport=None, source=source)


APPLE = "https://support.apple.com/en-us/"
MI = "https://www.mi.com/global/product/"
COMPARE = "https://www.apple.com/iphone/compare/"
PROFILES = {
    "iphoneduoinner": profile("Apple iPhone Duo inner", 1878, 2670, 480, COMPARE),
    "iphone18promax": profile("Apple iPhone 18 Pro Max", 1320, 2868, 480, COMPARE),
    "iphone18pro": profile("Apple iPhone 18 Pro", 1206, 2622, 480, COMPARE),
    "iphone17promax": profile("Apple iPhone 17 Pro Max", 1320, 2868, 480, COMPARE),
    "iphone17e": profile("Apple iPhone 17e", 1170, 2532, 480, COMPARE),
    "iphone16promax": profile("Apple iPhone 16 Pro Max", 1320, 2868, 480, COMPARE),
    "iphone16": profile("Apple iPhone 16", 1179, 2556, 480, COMPARE),
    "iphone16plus": profile("Apple iPhone 16 Plus", 1290, 2796, 480, COMPARE),
    "iphone16e": profile("Apple iPhone 16e", 1170, 2532, 480, COMPARE),
    "iphone15pro": profile("Apple iPhone 15 Pro", 1179, 2556, 480, COMPARE),
    "iphone15promax": profile("Apple iPhone 15 Pro Max", 1290, 2796, 480, COMPARE),
    "iphone15plus": profile("Apple iPhone 15 Plus", 1290, 2796, 480, COMPARE),
    "iphone14pro": profile("Apple iPhone 14 Pro", 1179, 2556, 480, COMPARE),
    "iphone14promax": profile("Apple iPhone 14 Pro Max", 1290, 2796, 480, COMPARE),
    "iphone14": profile("Apple iPhone 14", 1170, 2532, 480, COMPARE),
    "iphone14plus": profile("Apple iPhone 14 Plus", 1284, 2778, 480, COMPARE),
    "iphone13pro": profile("Apple iPhone 13 Pro", 1170, 2532, 480, COMPARE),
    "iphone13promax": profile("Apple iPhone 13 Pro Max", 1284, 2778, 480, COMPARE),
    "iphone13mini": profile("Apple iPhone 13 mini", 1080, 2340, 480, COMPARE),
    "iphone13": profile("Apple iPhone 13", 1170, 2532, 480, COMPARE),
    "iphoneduoouter": profile("Apple iPhone Duo outer", 1398, 2034, 480, COMPARE),
    "a27-5g": profile("Samsung Galaxy A27 5G", 1080, 2340, 420, "https://www.samsung.com/uk/smartphones/galaxy-a/galaxy-a27-5g-black-128gb-sm-a276bzkbeub/"),
    "a37-5g": profile("Samsung Galaxy A37 5G", 1080, 2340, 420, "https://www.samsung.com/uk/smartphones/galaxy-a/galaxy-a37-5g-awesome-charcoal-256gb-sm-a376bzageub/"),
    "a57-5g": profile("Samsung Galaxy A57 5G", 1080, 2340, 420, "https://www.samsung.com/uk/smartphones/galaxy-a/galaxy-a57-5g-awesome-navy-256gb-sm-a576bdbdeub/"),
    "xiaomi-15": profile("Xiaomi 15", 1200, 2670, 480, MI+"xiaomi-15/specs/"),
    "redmi-note-14": profile("Redmi Note 14", 1080, 2400, 440, MI+"redmi-note-14/specs/"),
    "poco-x7-pro": profile("POCO X7 Pro", 1220, 2712, 480, MI+"poco-x7-pro/specs/"),
    "poco-f7": profile("POCO F7", 1280, 2772, 480, MI+"poco-f7/specs/"),
    "a17-5g": profile("Samsung Galaxy A17 5G", 1080, 2340, 420, "https://www.samsung.com/uk/smartphones/galaxy-a/galaxy-a17-5g-black-128gb-sm-a176bzkaeub/"),
    "s26-fe": profile("Samsung Galaxy S26 FE", 1080, 2340, 420, "https://www.samsung.com/uk/smartphones/galaxy-s/galaxy-s26-fe-pistachio-128gb-sm-s741blgdeub/"),
    "pura80-pro": profile("HUAWEI Pura 80 Pro", 1276, 2848, 480, "https://consumer.huawei.com/en/phones/pura80-pro/specs/"),
    "xiaomi-14": profile("Xiaomi 14", 1200, 2670, 480, "https://www.mi.com/global/product/xiaomi-14/specs/"),
    "redmi-pad-se": profile("Redmi Pad SE", 1200, 1920, 240, "https://www.mi.com/global/product/redmi-pad-se/specs/"),
    "poco-f6": profile("POCO F6", 1220, 2712, 480, "https://www.mi.com/global/product/poco-f6/specs/"),
    "poco-m6-pro": profile("POCO M6 Pro", 1080, 2400, 440, "https://www.mi.com/global/product/poco-m6-pro/specs/"),
    "poco-c65": profile("POCO C65", 720, 1600, 320, "https://www.mi.com/global/product/poco-c65/specs/"),
    "redmi-13c": profile("Redmi 13C", 720, 1600, 320, "https://www.mi.com/global/product/redmi-13c/specs/"),
    "pixel11": profile("Google Pixel 11", 1080, 2424, 420, "https://support.google.com/pixelphone/answer/7158570?hl=en"),
    "x9b": profile("HONOR X9b 5G", 1200, 2652, 480, "https://www.honor.com/ph/phones/honor-x9b/spec/"),
    "a60": profile("OPPO A60", 720, 1604, 320, "https://www.oppo.com/ph/smartphones/series-a/a60/specs/"),
    "c67": profile("realme C67", 1080, 2400, 440, "https://www.realme.com/ph/realme-c67/specs"),
    "y28": profile("vivo Y28", 720, 1608, 320, "https://www.vivo.com/ph/products/param/y28"),
    "air": profile("Apple iPhone Air", 1260, 2736, 480, "https://www.apple.com/iphone-air/specs/"),
    "iphone17pro": profile("Apple iPhone 17 Pro", 1206, 2622, 480, "https://support.apple.com/en-ph/125090"),
    "iphone17": profile("Apple iPhone 17", 1206, 2622, 480, "https://www.apple.com/iphone-17/specs/"),
    "iphone15": profile("Apple iPhone 15", 1179, 2556, 480, APPLE+"111831"),
    "iphone16pro": profile("Apple iPhone 16 Pro", 1206, 2622, 480, APPLE+"121031"),
    "redmi-note-13": profile("Redmi Note 13", 1080, 2400, 440, MI+"redmi-note-13/specs/"),
    "poco-x6-pro": profile("POCO X6 Pro", 1220, 2712, 480, MI+"poco-x6-pro/specs/"),
}


def validate(step):
    action = step["action"]
    if action == "gsm_signal":
        integer(step["asu"],0,31,"GSM ASU")
    if action == "display_layout":
        if step["orientation"] not in (*ROTATION,"auto") or step["cutout"] not in (*CUTOUTS,"none","keep"):
            raise ValueError("Select a supported orientation and cutout")
    if action == "intermittent":
        integer(step["cycles"],1,5,"Cycles")
        for key in ("offline_seconds","online_seconds"):
            integer(step[key],1,15,key)
    if action == "jitter":
        delay = integer(step["latency"],1,1500,"Latency")
        integer(step["variation"],1,delay,"Delay variation")
    if action == "display_profile" and str(step["profile"]) not in PROFILES:
        raise ValueError("Unknown device profile")
    if action == "display_custom":
        w = integer(step["width"], 480, 3200, "Width")
        h = integer(step["height"], 480, 3200, "Height")
        dpi = integer(step["dpi"], 120, 640, "Density")
        if min(w,h)*160 < 280*dpi or max(w,h) > 3*min(w,h) or w*h > 6000000:
            raise ValueError("Unsafe display size or density")
    if action == "font_scale":
        integer(step["percent"], 70, 200, "Font percent")
    if action == "network_custom":
        for key in ("up", "down"):
            integer(step[key], 1, 500000, key)
        low = integer(step["minimum"], 0, 3000, "Minimum delay")
        integer(step["maximum"], low, 3000, "Maximum delay")
    if action == "runtime_watch":
        integer(step["seconds"], 1, 60, "Sampling seconds")


def display(shell):
    state = {}
    for field, pattern in (("size", r"\d{2,5}x\d{2,5}"), ("density", r"\d{2,4}")):
        raw = shell(["wm", field])
        values = dict(re.findall(r"(?m)^(Physical|Override) "+field+": ("+pattern+r")\s*$", raw))
        if "Physical" not in values or ("Override" in raw and "Override" not in values):
            raise ValueError("Cannot verify display "+field)
        state[field] = values.get("Override", "reset")
        state["effective_"+field] = values.get("Override", values["Physical"])
    font = shell(["settings","get","system","font_scale"])
    if not re.fullmatch(r"(?:null|[0-9](?:\.\d{1,8})?)", font):
        raise ValueError("Cannot verify font scale")
    state["font"] = font
    return state


def apply_display(shell, before, target):
    for key in ("size", "density"):
        if before[key] != target[key]:
            shell(["wm", key, target[key]])
    font = target["font"]
    if font != before["font"]:
        shell(["settings","delete","system","font_scale"] if font == "null" else
              ["settings","put","system","font_scale",font])
    actual = display(shell)
    for key in ("size","density","font"):
        if key != "font" and actual["effective_" + key] == target[key]:
            continue  # Android omits an override equal to its physical value.
        if actual[key] != target[key] and not (key == "font" and "null" not in (font,actual[key])
                                               and float(font) == float(actual[key])):
            raise ValueError("Display readback mismatch. Use Restore display")
    return actual


def probe(shell, project, speed, fallback=None):
    upload = speed == "upload"
    if upload:
        url = "https://speed.cloudflare.com/__up"
    elif speed:
        url = "https://speed.cloudflare.com/__down?bytes=1000000"
    else:
        path = ROOT / "diagnostic-endpoints.json"
        if not path.is_file():
            raise ValueError("No local backend health endpoint configured")
        url = json.loads(path.read_text()).get(project)
        if not isinstance(url,str) or not re.fullmatch(r"https://[A-Za-z0-9.-]+/[A-Za-z0-9_./-]*",url):
            raise ValueError("Configure an approved HTTPS health path without credentials or query")
    fmt = " ".join("%{"+k+"}" for k in ("http_code","size_download","time_namelookup","time_connect","time_appconnect","time_starttransfer","time_total"))
    # The remote shell receives only fixed options and a quoted, locally approved URL.
    cmd = ["curl","-q","-s","--max-time","12","--max-filesize","1000000","-o","/dev/null","-w",fmt,url]
    prefix = ""
    if upload:
        prefix = "head -c 1000000 /dev/zero | "
        cmd[-2] = fmt.replace("size_download","size_upload")
        cmd[-1:-1] = ["--data-binary","@-"]
    origin = "Android curl"
    raw = shell([prefix+shlex.join(cmd)+' 2>/dev/null; echo " $?"'])
    if fallback and (raw.strip() in ("126","127","2") or raw.endswith(" 2")):
        raw = fallback("upload" if upload else "download",url)
        origin = "Android HTTPS helper"
    if not re.fullmatch(r"\d{3} \d+(?: \d+(?:\.\d+)?){5} \d+",raw):
        raise ValueError("Device curl unavailable or unsupported")
    status, size, dns, tcp, tls, first, total, code = map(float, raw.split())
    outcome = {6:"dns",7:"connect",28:"timeout",35:"tls",60:"certificate",63:"payload limit"}.get(code,"transfer failed")
    if not code:
        outcome = "authentication required" if status in (401,403) else "reachable" if 200 <= status < 300 else "HTTP error"
    result = dict(origin=origin, outcome=outcome, http=int(status), curl_exit=int(code),
                  bytes=int(size), total_ms=total*1000, dns_ms=dns*1000 if dns else None,
                  tcp_ms=(tcp-dns)*1000 if tcp else None, tls_ms=(tls-tcp)*1000 if tls else None,
                  first_byte_ms=first*1000 if first else None)
    if speed and not code and 200 <= status < 300 and size == 1000000 and total > 0:
        result["upload_mbps_including_setup" if upload else "download_mbps_including_setup"] = 8/total
    if origin != "Android curl":
        result["helper_exit"] = result.pop("curl_exit")
    return result


def signals(log, pid):
    # Emit only predefined labels. Messages, tags and arbitrary class names can contain secrets.
    rows = []
    for match in re.finditer(r"(?m)^(\d\d-\d\d \d\d:\d\d:\d\d\.\d{3})\s+"+re.escape(pid)+r"\s+\d+\s+([WEF])\s+(.+)$",log):
        stamp, level, body = match.groups()
        category = "other"
        for name, pattern in (("crash","fatal exception|fatal signal"), ("ANR",r"\bANR\b"),
                              ("TLS","SSL|certificate"), ("DNS","UnknownHost"),
                              ("timeout","timeout|timed out"), ("permission","SecurityException|permission denied"),
                              ("promise rejection","unhandled promise|unhandled rejection"),
                              ("JavaScript","ReactNativeJS|Hermes|TypeError|ReferenceError"),
                              ("memory","OutOfMemory"), ("native","AndroidRuntime|Exception")):
            if re.search(pattern,body,re.I):
                category = name
                break
        rows.append(dict(timestamp=stamp, category=category, pid=int(pid), source="app",
                         severity="fatal" if category=="crash" or level=="F" else "error" if level=="E" else "warning"))
    return rows


def lifecycle(log, package):
    """Android EventLog tags carry [user, pid, process, ...]. Drop all payload text."""
    rows = []
    for match in re.finditer(r"(?m)^(\d\d-\d\d \d\d:\d\d:\d\d\.\d{3})\s+\d+\s+\d+\s+[IVDWEF]\s+"
                             r"am_(anr|crash|proc_died)\s*:\s*\[\d+,(\d+),([^,\]]+)", log):
        stamp, tag, pid, process = match.groups()
        if process == package or process.startswith(package+":"):
            rows.append(dict(timestamp=stamp, category=tag, pid=int(pid), source="events",
                             severity="warning" if tag=="proc_died" else "fatal"))
    return rows[-30:]


ROTATION = {"portrait":"0","landscape":"1","reverse_portrait":"2","reverse_landscape":"3"}
CUTOUTS = ("corner","double","tall","waterfall","hole","punch","wide","narrow")
PREFIX = "com.android.internal.display.cutout.emulation."


def layout(shell):
    overlays = shell(["cmd","overlay","list","--user","0"])
    enabled, available = [], []
    for status, suffix in re.findall(r"(?m)^\[([ xX])\] "+re.escape(PREFIX)+r"([\w.]+)$",overlays):
        if suffix in CUTOUTS:
            available.append(suffix)
        if status != " ":
            enabled.append(suffix)
    if len(enabled)>1 or (enabled and enabled[0] not in CUTOUTS):
        raise ValueError("Unknown active cutout overlay. Restore locally first")
    auto, angle = [shell(["settings","get","system",key]) for key in ("accelerometer_rotation","user_rotation")]
    if auto == "null":
        auto = "0"
    if angle == "null":
        angle = "0"
    if auto not in ("0","1") or angle not in ROTATION.values():
        raise ValueError("Cannot read rotation baseline")
    return dict(auto=auto,angle=angle,cutout=enabled[0] if enabled else "none",available=available)


def orientation_policy(shell):
    raw = shell(["wm", "get-ignore-orientation-request"])
    match = re.search(r"\b(true|false)\b", raw)
    return match[1] if match else None


def apply_layout(shell, target):
    old = layout(shell)
    if target["cutout"] != old["cutout"]:
        if target["cutout"] not in ("none",*old["available"]):
            raise ValueError("Requested cutout overlay unavailable")
        for command, name in (("disable",old["cutout"]),("enable",target["cutout"])):
            if name != "none":
                shell(["cmd","overlay",command,"--user","0",PREFIX+name])
    if "ignore_request" in target:
        shell(["wm", "set-ignore-orientation-request", target["ignore_request"]])
    if "fixed_rotation" in target:
        shell(["wm", "fixed-to-user-rotation", target["fixed_rotation"]])
    shell(["wm", "user-rotation", "lock", target["angle"]])
    if target["auto"] == "1":
        shell(["wm", "user-rotation", "free"])
    for _ in range(10):
        actual = layout(shell)
        if all(actual[k] == target[k] for k in ("angle", "auto", "cutout")):
            if (("ignore_request" not in target or orientation_policy(shell) == target["ignore_request"])
                    and ("fixed_rotation" not in target or shell(["wm", "fixed-to-user-rotation"]) == target["fixed_rotation"])):
                return actual
        time.sleep(0.2)
    raise ValueError("Layout mismatch. Restore display on original AVD")


def primary_display(raw, header):
    sections = re.split(header, raw, flags=re.MULTILINE)
    if len(sections) == 1:
        return raw
    matches = [body for ident, body in zip(sections[1::2], sections[2::2]) if ident == "0"]
    if len(matches) != 1:
        raise ValueError("Cannot identify a unique primary Android display")
    return matches[0]


def viewport(raw):
    # Keep only primary display geometry, never window titles.
    match = re.search(r"\bcur=(\d{2,5})x(\d{2,5})\b", raw)
    if not match:
        return None
    width, height = map(int, match.groups())
    return {"width": width, "height": height,
            "orientation": "landscape" if width > height else "portrait" if height > width else "square"}


def insets(raw):
    # Only retain numeric cutout insets, never window titles or packages.
    match = re.search(r"DisplayCutout\{insets=Rect\((\d+), (\d+) - (\d+), (\d+)\)",raw)
    return dict(zip(("left","top","right","bottom"), map(int,match.groups()))) if match else None


def ping_result(raw):
    sent = re.search(r"(\d+) packets transmitted, (\d+) (?:packets )?received", raw)
    if not sent or int(sent[1]) != 10 or int(sent[2]) > 10:
        raise ValueError("Device ICMP unavailable or incomplete")
    samples = [float(x) for x in re.findall(r"time=(\d+(?:\.\d+)?)\s*ms",raw)]
    changes = [abs(a-b) for a,b in zip(samples,samples[1:])]
    return dict(origin="Android ping", target="1.1.1.1", sent=10, received=int(sent[2]),
                loss_percent=10*(10-int(sent[2])), rtt_ms=samples,
                mean_absolute_rtt_change_ms=sum(changes)/len(changes) if changes else None)


def transfer(lab, base, mode, url):
    from adm_android import tool
    from pathlib import Path
    import uuid
    runner, work = lab.runner, lab.work
    dex = work / "classes.dex"
    if not dex.is_file():
        runner.run(work,[tool(runner.env,"javac"),"--release","8","-d",str(work),
                         str(Path(__file__).with_name("AdmTransfer.java"))],"Compile device HTTPS helper",quiet=True)
        runner.run(work,[tool(runner.env,"d8"),"--min-api","26","--output",str(work),
                         str(work/"AdmTransfer.class")],"Prepare device HTTPS helper",quiet=True)
    # Only the randomly named helper is staged. Never pass credentials or user commands.
    remote = "/data/local/tmp/adm-"+uuid.uuid4().hex+".dex"
    command = shlex.join(["timeout","15","app_process","/system/bin","AdmTransfer",mode,url])
    script = f"umask 077; trap 'rm -f {remote}' EXIT; cat >{remote} && chmod 444 {remote} && CLASSPATH={remote} {command}"
    return runner.run(work,base+["shell","-T",script],"Run Android HTTPS fallback",quiet=True,
                      input_data=dex.read_bytes(),capture=True,limit=4096).decode().strip()


def gsm(raw):
    # Only accept a single active GSM radio with an exactly reversible dBm/ASU pair.
    rows = re.findall(r"(?m)^\s*mSignalStrength=.*?CellSignalStrengthGsm:\s+rssi=(-?\d+)\s+ber=(\d+).*?primary=CellSignalStrengthGsm\b",raw)
    if len(rows)==1:
        dbm, ber = map(int,rows[0])
        if -113 <= dbm <= -51 and (dbm+113)%2==0 and ber in (*range(8),99):
            return [(dbm+113)//2,ber]
    raise ValueError("Signal control requires one active GSM radio with readable RSSI and BER")
