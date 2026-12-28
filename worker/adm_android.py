"""Local Android tools, signing verification, and installed Expo APK inspection."""
import io
import json
import os
import pathlib
import re
import shutil
import struct
import sys
import time
import xml.etree.ElementTree as ET
import zipfile

if __name__ == "__main__":  # Cache files would break the signature of the installed app.
    sys.dont_write_bytecode = True

from adm_store import contained, digest_file
from adm_process import Failed

ATTR = "{http://schemas.android.com/apk/res/android}"
SDK = (pathlib.Path(os.environ.get("LOCALAPPDATA", pathlib.Path.home() / "AppData/Local")) / "Android/Sdk" if sys.platform == "win32"
       else pathlib.Path.home() / "Library/Android/sdk")

def environment(base):
    env = dict(base)
    java_home = env.get("JAVA_HOME")
    if not java_home and sys.platform == "darwin" and not shutil.which("javac", path=env["PATH"]):
        studio = pathlib.Path("/Applications/Android Studio.app/Contents/jbr/Contents/Home")
        if (studio / "bin/javac").is_file():
            java_home = env["JAVA_HOME"] = str(studio)
    if not java_home and sys.platform == "win32" and not shutil.which("javac", path=env["PATH"]):
        studio = pathlib.Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Android/Android Studio/jbr"
        if (studio / "bin/javac.exe").is_file():
            java_home = env["JAVA_HOME"] = str(studio)
    sdk = env.get("ANDROID_HOME") or env.get("ANDROID_SDK_ROOT")
    if not sdk and SDK.is_dir():
        sdk = str(SDK)
    if sdk:
        env.setdefault("ANDROID_HOME", sdk)
    if java_home:
        env["PATH"] = str(pathlib.Path(java_home) / "bin") + os.pathsep + env["PATH"]
    return env

def tool(env, name, required=True):
    sdk = env.get("ANDROID_HOME") or env.get("ANDROID_SDK_ROOT")
    paths = []
    if sdk:
        root = pathlib.Path(sdk)
        paths = [root / "platform-tools" / name, root / "emulator" / name,
                 root / "cmdline-tools/latest/bin" / name]
        def version(path):
            return (bool(re.fullmatch(r"[\d.]+", path.name)), [int(x) for x in re.findall(r"\d+", path.name)])
        for directory in ("build-tools", "cmdline-tools"):
            for child in sorted((root / directory).glob("*"), key=version, reverse=True):
                paths.append(child / ("bin" if directory == "cmdline-tools" else "") / name)
    if sys.platform == "win32":
        paths = [path.with_name(path.name + end) for path in paths for end in (".exe", ".bat")]
    actual = next((str(path) for path in paths if path.is_file() and os.access(path, os.X_OK)), None)
    actual = actual or shutil.which(name, path=env["PATH"])
    if not actual and required:
        raise ValueError(f"Missing {name}. Open Environment diagnostics and install the required tool.")
    return actual

# Fixed allowlist: discovery is read-only and never launches a tool or scans user files.
QA_CLI_TOOLS = ("scrcpy", "appium", "newman", "postman", "maestro", "playwright",
                "docker", "xcodebuild", "xcrun", "python3", "mitmproxy")
QA_APP_BUNDLES = {
    "Postman": ("Postman.app",),
    "Appium Inspector": ("Appium Inspector.app", "Appium.app"),
    "Android Studio": ("Android Studio.app",),
    "Docker Desktop": ("Docker.app",),
    "Xcode": ("Xcode.app",),
    "Visual Studio Code": ("Visual Studio Code.app",),
    "Proxyman": ("Proxyman.app",),
    "Charles": ("Charles.app",),
}


def qa_tool_inventory(env, app_roots=None):
    """Report presence only; installed does not imply an authorized or ready runner."""
    roots = (pathlib.Path("/Applications"), pathlib.Path.home() / "Applications") if app_roots is None else tuple(app_roots)
    return {
        "cli": {name: bool(tool(env, name, required=False)) for name in QA_CLI_TOOLS},
        "desktop": {
            name: any((root / bundle / "Contents" / "Info.plist").is_file()
                      for root in roots for bundle in bundles)
            for name, bundles in QA_APP_BUNDLES.items()
        },
    }


def java_certificates(body):
    blocks = re.findall(r"(?im)^\s*(SHA1|SHA256):\s*([\dA-F:]+)\s*$", body)
    values = {}
    for key, fingerprint in blocks:
        if key.lower() in values:
            raise ValueError("Expected exactly one signing certificate")
        values[key.lower()] = fingerprint.replace(":", "").lower()
    return values

def apk_certificates(body):
    values = {}
    # Build Tools 37 labels the signing scheme instead of numbering each signer.
    counts = re.findall(r"(?im)^Number of signers: (\d+)\s*$", body)
    pattern = r"(?im)^(Signer #\d+|V\d+(?:\.\d+)? Signer:) certificate SHA-(1|256) digest:[ \t]*([\da-f:]+)[ \t]*$"
    signers = set()
    for signer, key, fingerprint in re.findall(pattern, body):
        if "sha" + key in values or (signer.endswith(":") and counts != ["1"]):
            raise ValueError("Expected exactly one APK signer")
        signers.add(signer)
        values["sha" + key] = fingerprint.replace(":", "").lower()
    if len(signers) != 1 or counts and counts != ["1"]:
        raise ValueError("Expected exactly one APK signer")
    return values

def check_certs(found, config):
    if not config["sha1"] or not config["sha256"]:
        raise ValueError("Pin the SHA-1 and SHA-256 from the existing release signing key")
    if found != {key: config[key] for key in ("sha1", "sha256")}:
        raise ValueError("Artifact signing certificate differs from the pinned signing identity")

def check_keystore(runner, config, cwd):
    if not config["keystore"] and not config["alias"]:
        return  # The trusted Gradle project can supply existing credentials independently.
    if not config["keystore"] or not config["alias"] or not pathlib.Path(config["keystore"]).is_file():
        raise ValueError("Select the existing keystore and alias")
    if not runner.env.get("ADM_STORE_PASSWORD"):
        raise ValueError("Add ADM_STORE_PASSWORD in Credentials to validate the configured keystore")
    args = [tool(runner.env, "keytool"), "-J-Duser.language=en", "-J-Duser.country=US",
            "-list", "-v", "-keystore", config["keystore"], "-alias", config["alias"], "-storepass:env", "ADM_STORE_PASSWORD"]
    output = runner.text(cwd, args, "Verify existing keystore alias", quiet=True)
    if "PrivateKeyEntry" not in output:
        raise ValueError("The configured alias does not contain a signing private key")
    check_certs(java_certificates(output), config)
    runner.env.update(ADM_KEYSTORE=config["keystore"], ADM_KEY_ALIAS=config["alias"])

def binary_apk_manifest(path):
    """Read signed APK AXML directly when the SDK's text renderer emits invalid XML."""
    with zipfile.ZipFile(path) as archive:
        entries = [entry for entry in archive.infolist() if entry.filename == "AndroidManifest.xml"]
        if len(entries) != 1 or entries[0].file_size > 8 * 1024 * 1024:
            raise ValueError("APK must contain one bounded compiled manifest")
        data = archive.read(entries[0])
    def u16(offset):
        return struct.unpack_from("<H", data, offset)[0]
    def u32(offset):
        return struct.unpack_from("<I", data, offset)[0]
    def chunk(offset, limit):
        kind, header, size = struct.unpack_from("<HHI", data, offset)
        if header < 8 or size < header or offset + size > limit:
            raise ValueError("Invalid compiled manifest chunk")
        return kind, header, size
    kind, header, size = chunk(0, len(data))
    if kind != 3 or header != 8 or size != len(data):
        raise ValueError("Expected an Android binary XML document")
    strings = None
    stack = []
    root = None
    def string(index):
        if index == 0xffffffff:
            return None
        if strings is None or index >= len(strings):
            raise ValueError("Invalid compiled manifest string index")
        return strings[index]
    def qualified(namespace, name):
        ns, local = string(namespace), string(name)
        if not local:
            raise ValueError("Missing compiled manifest name")
        return "{" + ns + "}" + local if ns else local
    offset = header
    while offset < size:
        typ, h, n = chunk(offset, size)
        end = offset + n
        if typ == 1:
            if strings is not None or h < 28:
                raise ValueError("Invalid compiled manifest string pool")
            count, styles, flags, start, style_start = struct.unpack_from("<IIIII", data, offset + 8)
            if h + 4 * (count + styles) > start or start > n:
                raise ValueError("Invalid compiled manifest string offsets")
            pool_end = offset + (style_start or n)
            if not offset + start <= pool_end <= end:
                raise ValueError("Invalid compiled manifest string pool bounds")
            def length(pos, utf8):
                width = 1 if utf8 else 2
                if pos + width > pool_end:
                    raise ValueError("Truncated manifest string length")
                value = data[pos] if utf8 else u16(pos)
                pos += width
                mask = 0x80 if utf8 else 0x8000
                if value & mask:
                    if pos + width > pool_end:
                        raise ValueError("Truncated manifest string length")
                    value = ((value & (mask - 1)) << (8 if utf8 else 16)) | (data[pos] if utf8 else u16(pos))
                    pos += width
                return value, pos
            strings = []
            for i in range(count):
                pos = offset + start + u32(offset + h + i * 4)
                utf8 = bool(flags & 0x100)
                chars, pos = length(pos, utf8)
                if utf8:
                    count_bytes, pos = length(pos, True)
                    encoding, terminator = "utf-8", b"\0"
                else:
                    count_bytes = chars * 2
                    encoding, terminator = "utf-16-le", b"\0\0"
                finish = pos + count_bytes
                if finish + len(terminator) > pool_end or data[finish:finish + len(terminator)] != terminator:
                    raise ValueError("Invalid compiled manifest string termination")
                strings.append(data[pos:finish].decode(encoding))
        elif typ == 0x0102:
            if h != 16 or n < 36:
                raise ValueError("Invalid compiled manifest start element")
            ns, name, attr_start, attr_size, attr_count = struct.unpack_from("<IIHHH", data, offset + h)
            first = offset + h + attr_start
            if attr_start < 20 or attr_size < 20 or first + attr_count * attr_size > end:
                raise ValueError("Invalid compiled manifest attributes")
            node = ET.Element(qualified(ns, name))
            for i in range(attr_count):
                pos = first + i * attr_size
                ans, aname, raw, value_size, reserved, value_type, value = struct.unpack_from("<IIIHBBI", data, pos)
                if value_size != 8 or reserved != 0:
                    raise ValueError("Invalid compiled manifest attribute value")
                key = qualified(ans, aname)
                if key in node.attrib:
                    raise ValueError("Duplicate compiled manifest attribute")
                if value_type == 3:
                    decoded = string(value)
                elif value_type == 0x12:
                    decoded = "true" if value else "false"
                elif value_type == 0x10:
                    decoded = str(value)
                elif value_type == 0x11:
                    decoded = hex(value)
                elif value_type == 1:
                    decoded = "@0x%08x" % value
                else:
                    # Never use an untyped raw value for security-relevant attributes.
                    decoded = "unsupported-type:0x%02x" % value_type
                if decoded is None:
                    raise ValueError("Missing compiled manifest attribute value")
                node.set(key, decoded)
            if stack:
                stack[-1].append(node)
            elif root is not None:
                raise ValueError("Multiple compiled manifest roots")
            else:
                root = node
            stack.append(node)
        elif typ == 0x0103:
            if h != 16 or n < 24 or not stack:
                raise ValueError("Invalid compiled manifest end element")
            if stack.pop().tag != qualified(u32(offset + h), u32(offset + h + 4)):
                raise ValueError("Mismatched compiled manifest element")
        elif typ not in (0x0180, 0x0100, 0x0101, 0x0104):
            raise ValueError("Unsupported compiled manifest chunk")
        offset = end
    if stack or root is None or root.tag != "manifest":
        raise ValueError("Incomplete compiled Android manifest")
    return root

def read_manifest(runner, cwd, path, command):
    try:
        if command is None:
            raise Failed("Android manifest tool unavailable")
        return ET.fromstring(runner.text(cwd, command, "Read Android package identity", quiet=True))
    except (ET.ParseError, Failed) as error:
        if path.suffix != ".apk":
            raise ValueError(f"Invalid AAB manifest XML ({getattr(error, 'position', 'tool failed')})") from error
        try:
            return binary_apk_manifest(path)
        except (ValueError, OSError, UnicodeError, struct.error, zipfile.BadZipFile) as fallback:
            raise ValueError(f"APK manifest XML failed ({getattr(error, 'position', 'tool failed')}); compiled manifest validation failed: {fallback}") from fallback

def inspect(runner, cwd, path, config):
    if path.suffix == ".apk":
        signer = [tool(runner.env, "apksigner"), "verify", "--verbose", "--print-certs", str(path)]
        values = apk_certificates(runner.text(cwd, signer, "Verify APK signature", quiet=True))
        try:
            manifest_tool = tool(runner.env, "apkanalyzer")
        except ValueError:
            manifest_tool = None
        manifest = [manifest_tool, "manifest", "print", str(path)] if manifest_tool else None
    elif path.suffix == ".aab":
        bundletool = config["bundletool"]
        if not bundletool or not pathlib.Path(bundletool).is_file():
            raise ValueError("Set your installed bundletool JAR path to verify AAB artifacts")
        args = [tool(runner.env, "jarsigner"), "-J-Duser.language=en", "-J-Duser.country=US", "-verify", "-verbose", str(path)]
        result = runner.text(cwd, args, "Verify AAB signature", quiet=True, limit=33_554_432)
        if not re.search(r"(?im)^jar verified\.$", result) or "unsigned entries" in result.lower():
            raise ValueError("AAB signature did not verify for every entry")
        args = [tool(runner.env, "keytool"), "-J-Duser.language=en", "-J-Duser.country=US",
                "-printcert", "-jarfile", str(path)]
        values = java_certificates(runner.text(cwd, args, "Verify AAB signing certificate", quiet=True))
        manifest = [tool(runner.env, "java"), "-jar", bundletool, "dump", "manifest", "--bundle=" + str(path)]
    else:
        raise ValueError("Expected an APK or AAB")
    check_certs(values, config)
    tree = read_manifest(runner, cwd, path, manifest)
    applications = tree.findall("application")
    if tree.tag != "manifest" or len(applications) != 1:
        raise ValueError("Expected exactly one Android manifest application")
    app = applications[0]
    if app.get(ATTR + "debuggable", "false") not in ("false", "0", "0x0"):
        raise ValueError("A signed release artifact is required")
    package = tree.get("package")
    if not config["package"] or package != config["package"]:
        raise ValueError("Android package differs from the configured identifier")
    version = int(tree.get(ATTR + "versionCode", "0"), 0)
    if not 0 < version <= 2100000000:
        raise ValueError("Android version code is outside the supported range")
    version_name = tree.get(ATTR + "versionName", "")
    return {"package": package, "version_code": version,
            "version_name": version_name if re.fullmatch(r"[A-Za-z0-9._+-]{1,80}", version_name) else None,
            **values}, app

def apk_resource(runner, cwd, apk, value):
    if not value.startswith("@"):
        return value
    if value.startswith("@string/"):
        name = value.removeprefix("@string/")
        args = [tool(runner.env, "apkanalyzer"), "resources", "value", "--config", "default",
                "--type", "string", "--name", name, str(apk)]
        return runner.text(cwd, args, f"Read APK string resource {name}", quiet=True).strip('"')
    if re.fullmatch(r"@0x[\da-fA-F]+", value):
        args = [tool(runner.env, "aapt2"), "dump", "resources", str(apk)]
        contents = runner.text(cwd, args, "Resolve APK resource table", quiet=True, limit=33_554_432)
        match = re.search(r"(?im)^\s*resource " + re.escape(value[1:]) + r"\s+string/\S+[^\n]*\n\s*\(\) \"([^\"\n]*)\"", contents)
        if match:
            return match[1]
    raise ValueError("Unable to resolve a required Expo resource in the APK")

def expo_apk(runner, cwd, apk, config):
    info, app = inspect(runner, cwd, apk, config["android"])
    meta = {child.get(ATTR + "name"): child.get(ATTR + "value", child.get(ATTR + "resource", ""))
            for child in app.findall("meta-data")}
    def read(name):
        return apk_resource(runner, cwd, apk, meta.get("expo.modules.updates." + name, ""))

    enabled, runtime, url = read("ENABLED"), read("EXPO_RUNTIME_VERSION"), read("EXPO_UPDATE_URL")
    if (enabled not in ("", "true", "0xffffffff", "-1") or read("CODE_SIGNING_CERTIFICATE")
            or read("DISABLE_ANTI_BRICKING_MEASURES") in ("true", "0xffffffff", "-1")):
        raise ValueError("APK must enable Expo Updates without update-signing configuration")
    headers = json.loads(read("UPDATES_CONFIGURATION_REQUEST_HEADERS_KEY") or "{}")
    channel = headers.get("expo-channel-name")
    with zipfile.ZipFile(apk) as archive:
        if "assets/fingerprint" not in archive.namelist() or "assets/app.manifest" not in archive.namelist():
            raise ValueError("Installed APK does not embed the Expo manifest and fingerprint asset")
        with archive.open("assets/fingerprint") as signed:
            fingerprint = signed.read(128).decode()
        with archive.open("assets/app.manifest") as embedded:
            manifest = json.loads(io.BufferedReader(embedded).read(2_097_152))
    expected = "https://u.expo.dev/" + config["ota"]["project"]
    runtime = runtime.removeprefix("string:")
    if runtime == "file:fingerprint":
        runtime = fingerprint
    if (not re.fullmatch(r"[a-f0-9]{40,64}", fingerprint) or runtime != fingerprint
            or manifest.get("runtimeVersion", runtime) != runtime or not manifest.get("id")
            or url != expected or not channel or channel != config["ota"]["channel"]):
        raise ValueError("APK runtime, embedded update, Expo project URL and channel must match the release target")
    return {**info, "project": config["ota"]["project"], "url": url, "channel": channel,
            "runtime": runtime, "fingerprint": runtime, "apk_sha256": digest_file(apk)}

def test_maestro(runner, checkout, project, apk, reports):
    config = project["android"]
    if not config["maestro"]:
        return
    if not config["avd"]:
        raise ValueError("Configure an Android Virtual Device to run Maestro")
    env = runner.env
    adb = tool(env, "adb")
    emulator = tool(env, "emulator")
    maestro = tool(env, "maestro")
    suite = contained(checkout, config["maestro"])
    if not suite.exists():
        raise ValueError("Maestro flow is missing")
    available = runner.text(checkout, [emulator, "-list-avds"], "Detect Android virtual devices")
    if config["avd"] not in available.splitlines():
        raise ValueError("Configured AVD does not exist. Create it in Android Studio.")
    serial = config["serial"] or "emulator-5554"
    m = re.fullmatch(r"emulator-(55[5-9][0-9]|5[6-7][0-9]{2})", serial)
    if not m or int(m[1]) % 2:
        raise ValueError("Use an even Android emulator port, for example emulator-5554")
    runner.run(checkout, [sys.executable, str(pathlib.Path(__file__).resolve()), adb, emulator, config["avd"],
                         serial, maestro, str(apk), str(suite), str(reports)], "Run Maestro on Android emulator")

def emulator_job(adb, emulator, avd, serial, maestro, apk, suite, reports):
    """Stay inside the supervised process group. Only stop an emulator launched here."""
    import subprocess
    reports = pathlib.Path(reports)
    reports.mkdir(parents=True, exist_ok=True)
    run = subprocess.run
    device = [adb, "-s", serial]
    initial = run(device + ["get-state"], capture_output=True, timeout=10, check=False)
    devices = run([adb, "devices"], capture_output=True, timeout=10, check=True).stdout
    in_use = any(line.split()[:1] == [serial.encode()] for line in devices.splitlines())
    started = None
    try:
        if initial.stdout.strip() != b"device":
            if in_use:
                raise ValueError("Selected emulator is already running but unavailable")
            started = subprocess.Popen([emulator, "-avd", avd, "-port", serial.split("-")[1],
                                        "-no-window", "-no-snapshot-save", "-no-audio"], stdout=subprocess.DEVNULL)
        for _ in range(180):
            if started and started.poll() is not None:
                raise ValueError("Android emulator exited while booting")
            boot = run(device + ["shell", "getprop", "sys.boot_completed"], capture_output=True, timeout=10, check=False)
            if boot.stdout.strip() == b"1":
                break
            time.sleep(2)
        else:
            raise ValueError("Android emulator did not boot")
        actual = run(device + ["emu", "avd", "name"], capture_output=True, timeout=10, check=True)
        if actual.stdout.decode().splitlines()[0].strip() != avd:
            raise ValueError("Selected serial is running a different AVD")
        run(device + ["install", "-r", apk], check=True)
        result = run([maestro, "--device", serial, "test", "--format", "JUNIT", "--output", str(reports / "maestro.xml"),
                      "--test-output-dir", str(reports), suite], check=False)
        with (reports / "emulator.png").open("wb") as screenshot:
            capture = run(device + ["exec-out", "screencap", "-p"], stdout=screenshot, check=False)
        if capture.returncode:
            (reports / "emulator.png").unlink(missing_ok=True)
        return result.returncode
    finally:
        if started:
            started.terminate()
            try:
                started.wait(10)
            except subprocess.TimeoutExpired:
                started.kill()
                started.wait()

if __name__ == "__main__":
    try:
        sys.exit(emulator_job(*sys.argv[1:]))
    except (ValueError, OSError, IndexError) as error:
        sys.exit(str(error))
