"""Parts of native-acceptance.py that are tested on their own: a real Android build, and a read-only look at the installed ADM."""
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
WORKER = ROOT / "worker/adm_worker.py"
AGP, KOTLIN = "8.12.0", "2.1.20"  # Runs on Gradle 8.13 and later.
PACKAGE = "com.example.admacceptance"
SOURCES = {
    "settings.gradle": """pluginManagement { repositories { google(); mavenCentral(); gradlePluginPortal() } }
dependencyResolutionManagement { repositories { google(); mavenCentral() } }
rootProject.name = 'adm-acceptance'
include ':app'
""",
    "gradle.properties": "android.useAndroidX=true\nandroid.builder.sdkDownload=false\norg.gradle.daemon=false\norg.gradle.jvmargs=-Xmx2g\n",
    ".gitignore": "build/\n.gradle/\n.kotlin/\nlocal.properties\n",
    "app/build.gradle": f"""plugins {{
    id 'com.android.application' version '{AGP}'
    id 'org.jetbrains.kotlin.android' version '{KOTLIN}'
}}
android {{
    namespace '{PACKAGE}'
    compileSdk @SDK@
    buildToolsVersion '@TOOLS@'
    defaultConfig {{ applicationId '{PACKAGE}'; minSdk 24; targetSdk @SDK@; versionCode 1; versionName '1.0' }}
    compileOptions {{ sourceCompatibility JavaVersion.VERSION_17; targetCompatibility JavaVersion.VERSION_17 }}
    kotlinOptions {{ jvmTarget = '17' }}
    signingConfigs {{ release {{ storeFile file('@KEYSTORE@'); storePassword 'acceptance'; keyAlias 'acceptance'; keyPassword 'acceptance' }} }}
    buildTypes {{ release {{ signingConfig signingConfigs.release }} }}
    lint {{ checkReleaseBuilds false }}
}}
""",
    "app/src/main/AndroidManifest.xml": """<manifest xmlns:android="http://schemas.android.com/apk/res/android">
    <application android:label="ADM acceptance"><activity android:name=".MainActivity" android:exported="false"/></application>
</manifest>
""",
    "app/src/main/java/com/example/admacceptance/MainActivity.kt": f"package {PACKAGE}\n\nclass MainActivity : android.app.Activity()\n",
}

# The desktop action would also start a background worker.
QUEUE = """import sys
import adm_store as store
with store.database() as db:
    print(store.queue(db, store.project_row(db, sys.argv[1]), "build", {"format": "apk"}))"""


def version(text):
    return tuple(int(part) for part in re.findall(r"\d+", text))


def gradles():
    """Gradle releases already on this Mac, as (version, program). Nothing is installed."""
    found = [(version(match[1]), path) for path in (Path.home() / ".gradle/wrapper/dists").glob("*/*/gradle-*/bin/gradle")
             if (match := re.fullmatch(r"gradle-([\d.]+)", path.parents[1].name))]
    if program := shutil.which("gradle", path=os.environ.get("PATH", "") + ":/opt/homebrew/bin:/usr/local/bin"):
        text = subprocess.run([program, "--version"], capture_output=True, text=True, timeout=120).stdout
        if match := re.search(r"(?m)^Gradle ([\d.]+)$", text):
            found.append((version(match[1]), Path(program)))
    return sorted(found)


def android_build(folder, env):
    """Build and verify a signed release APK through ADM's own queue, in throwaway state with a throwaway key.
    The app, its key, the Gradle home and ADM's state all live in folder. Only the installed SDK and JDK are used."""
    folder = Path(folder).resolve()
    sys.path.insert(0, str(ROOT / "worker"))
    import adm_android as android
    base = android.environment(env)
    if not base.get("ANDROID_HOME"):
        raise ValueError("No Android SDK found")
    sdk = Path(base["ANDROID_HOME"])
    levels = [n for path in (sdk / "platforms").glob("android-*") if (n := path.name[8:]).isdigit() and 34 <= int(n) <= 36]
    tools = [path.name for path in (sdk / "build-tools").glob("*") if re.fullmatch(r"[\d.]+", path.name) and version(path.name) >= (35,)]
    usable = [row for row in gradles() if (8, 13) <= row[0] < (10,)]
    if not (levels and tools and usable):
        raise ValueError(f"This test needs Android platform 34 to 36, build tools 35 or later and Gradle 8.13 to 9. Found platforms {levels}, "
                         f"build tools {tools}, Gradle {['.'.join(map(str, row[0])) for row in gradles()]}")
    # 8.14.x is what current Expo and React Native projects use; prefer it over a newer major version.
    number, gradle = max((row for row in usable if row[0] < (9,)), default=usable[-1])
    level, build_tools = max(levels, key=int), max(tools, key=version)

    store = folder / "throwaway.p12"
    keytool = [android.tool(base, "keytool"), "-J-Duser.language=en", "-J-Duser.country=US"]
    secret = ["-keystore", str(store), "-storepass", "acceptance", "-alias", "acceptance"]

    def run(*argv, cwd=folder, **options):
        done = subprocess.run(argv, cwd=cwd, env=base, capture_output=True, text=True, timeout=options.pop("timeout", 120), **options)
        if done.returncode:
            raise ValueError(f"{Path(argv[0]).name}: " + (done.stdout + done.stderr)[-800:])
        return done.stdout
    run(*keytool, "-genkeypair", "-storetype", "PKCS12", "-keyalg", "RSA", "-keysize", "2048", "-validity", "2",
        "-dname", "CN=ADM acceptance", *secret)
    certificate = android.java_certificates(run(*keytool, "-list", "-v", *secret))

    source = folder / "android-source"
    for name, text in SOURCES.items():
        path = source / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text.replace("@SDK@", level).replace("@TOOLS@", build_tools).replace("@KEYSTORE@", str(store)))
    wrapper = source / "gradlew"
    wrapper.write_text(f"#!/bin/sh\nexec '{gradle}' \"$@\"\n")
    wrapper.chmod(0o755)
    git = ["git", "-c", "user.name=ADM acceptance", "-c", "user.email=acceptance@example.invalid", "-c", "commit.gpgsign=false"]
    for args in (["init", "-qb", "main"], ["add", "-A"], ["commit", "-qm", "Acceptance app"]):
        run(*git, *args, cwd=source)

    base["GRADLE_USER_HOME"] = str(folder / "gradle-home")
    worker = [sys.executable, str(WORKER)]

    def call(action, **data):
        reply = json.loads(run(*worker, "call", cwd=ROOT / "worker", input=json.dumps({"action": action, "data": data})))
        if "error" in reply:
            raise ValueError(f"{action}: {reply['error']}")
        return reply["ok"]
    project = call("enroll_project", confirmed=True, project={
        "name": "ADM acceptance", "adapter": "android", "source_type": "local_git", "repo": str(source), "branch": "main", "directory": ".",
        "platforms": ["android"], "auto": False, "retries": 0, "timeout": 2700, "commands": {"unit": ["/usr/bin/true"]},
        "android": {"package": PACKAGE, **certificate}})["id"]
    # The review step for this generated app only, in this throwaway state only.
    call("source_approve", project=project, sha=call("source_status", project=project)["head"], confirmed=True)
    started = time.time()
    # --once handles one job and starts no background service, so nothing outlives this test.
    job = int(run(sys.executable, "-c", QUEUE, project, cwd=ROOT / "worker"))
    run(*worker, "worker", "--once", cwd=ROOT / "worker", timeout=3000)
    with sqlite3.connect(folder / "state/jobs.sqlite") as db:
        state, detail = db.execute("SELECT state,detail FROM jobs WHERE id=?", (job,)).fetchone()
        log = "\n".join(row[0] for row in db.execute("SELECT message FROM logs WHERE job=? ORDER BY id DESC LIMIT 40", (job,)).fetchall()[::-1])
    if state != "success":
        raise ValueError(f"build {state}: {detail}\n{log[-1100:]}")
    return f"Signed APK verified in {time.time() - started:.0f}s with Gradle {'.'.join(map(str, number))}, Android {level}, build tools {build_tools}"


def installed_health(live, agent, host):
    """Why the installed ADM reports problems. Reads its files and never writes, repairs or migrates them."""
    import plistlib
    live, agent = Path(live), Path(agent)
    boot = None
    if sys.platform == "darwin":
        text = subprocess.run(["/usr/sbin/sysctl", "-n", "kern.boottime"], capture_output=True, text=True, timeout=10).stdout
        boot = float(match[1]) if (match := re.search(r"sec = (\d+)", text)) else None
    day = lambda value: datetime.fromtimestamp(value, timezone.utc).isoformat(timespec="seconds") if value else None
    report = {"last_restart": day(boot), "folders": [], "audit": {}, "login_agent": {}}

    db = sqlite3.connect(f"file:{live / 'jobs.sqlite'}?mode=ro", uri=True, timeout=10)
    try:
        saved = [json.loads(row[0]) for row in db.execute("SELECT value FROM settings WHERE key LIKE 'host_file_roots:%'")]
    finally:
        db.close()
    for row in (row for rows in saved for row in (rows or {}).values()):
        entry = {"path": row["path"]}
        try:
            info = os.lstat(row["path"])
            born = getattr(info, "st_birthtime", None)
            entry.update(device_number_changed=info.st_dev != row["dev"], folder_id_changed=info.st_ino != row["ino"],
                         created_after_enrollment=None if born is None else born > row["created"])
        except OSError as error:
            entry["error"] = type(error).__name__
        if boot:
            entry["restarted_since_enrollment"] = boot > row["created"]
        report["folders"].append(entry)

    for path in sorted(live.glob("host-audit*.jsonl")):
        result = host.audit_report(path)
        report["audit"][path.name] = {**result, "problems": [{**row, "at": day(row["at"])} for row in result["problems"]]}

    login = report["login_agent"] = {"file": agent.is_file()}
    if agent.is_file():
        settings = plistlib.loads(agent.read_bytes())
        arguments = settings.get("ProgramArguments") or [""]
        login.update(starts_at_login=settings.get("RunAtLoad") is True, restarts_after_crash=settings.get("KeepAlive") is True,
                     program_exists=all(Path(item).exists() for item in arguments if item.startswith("/")))
    if sys.platform == "darwin":
        target, label = f"gui/{os.getuid()}", agent.stem
        ask = lambda *args: subprocess.run(["/bin/launchctl", *args], capture_output=True, text=True, timeout=10)
        login.update(loaded=ask("print", f"{target}/{label}").returncode == 0,
                     disabled=bool(re.search(rf'"{re.escape(label)}" => (disabled|true)', ask("print-disabled", target).stdout)))
        login["tunnel_agents"] = {path.name: ask("print", f"{target}/{path.stem}").returncode == 0
                                  for path in sorted(agent.parent.glob("*tunnel*.plist"))}
    return report
