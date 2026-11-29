"""Local Android tools, signing verification, and installed Expo APK inspection."""
import io
import json
import os
import pathlib
import re
import shutil
import sys
import time
import xml.etree.ElementTree as ET
import zipfile

from adm_store import contained, digest_file

ATTR = "{http://schemas.android.com/apk/res/android}"
SDK = pathlib.Path.home() / "Library/Android/sdk"

def environment(base):
    env = dict(base)
    java_home = env.get("JAVA_HOME")
    if not java_home and sys.platform == "darwin" and not shutil.which("javac", path=env["PATH"]):
        studio = pathlib.Path("/Applications/Android Studio.app/Contents/jbr/Contents/Home")
        if (studio / "bin/javac").is_file():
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
    actual = next((str(path) for path in paths if path.is_file() and os.access(path, os.X_OK)), None)
    actual = actual or shutil.which(name, path=env["PATH"])
    if not actual and required:
        raise ValueError(f"Missing {name}. Open Environment diagnostics and install the required tool.")
    return actual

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
    signers = set()
    for signer, key, fingerprint in re.findall(r"(?im)^Signer #(\d+) certificate SHA-(1|256) digest:\s*([\da-f:]+)\s*$", body):
        signers.add(signer)
        values["sha" + key] = fingerprint.replace(":", "").lower()
    if len(signers) != 1:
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

def inspect(runner, cwd, path, config):
    if path.suffix == ".apk":
        signer = [tool(runner.env, "apksigner"), "verify", "--print-certs", str(path)]
        values = apk_certificates(runner.text(cwd, signer, "Verify APK signature", quiet=True))
        manifest = [tool(runner.env, "apkanalyzer"), "manifest", "print", str(path)]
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
    tree = ET.fromstring(runner.text(cwd, manifest, "Read Android package identity", quiet=True))
    app = tree.find("application")
    if app is None or app.get(ATTR + "debuggable") in ("true", "0xffffffff"):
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
