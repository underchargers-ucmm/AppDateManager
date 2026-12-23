"""Local development iOS build and exact-device installation."""
import json
import plistlib
import re
import shutil
import sys
from datetime import datetime, timezone

from adm_preflight import Blocked
from adm_store import database, project_row

KIND = "ios-app"


def configuration(project):
    env = project["env"]
    cfg = {k: env.get(v, "") for k, v in {
        "bundle": "IOS_BUNDLE_IDENTIFIER", "team": "IOS_DEVELOPMENT_TEAM",
        "device": "IOS_DEVICE_UDID", "scheme": "IOS_SCHEME",
    }.items()}
    if project["adapter"] not in ("expo", "react-native", "ios"):
        raise ValueError("Select an Expo, React Native or iOS project")
    if not (re.fullmatch(r"[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+", cfg["bundle"])
            and re.fullmatch(r"[A-Z0-9]{10}", cfg["team"])
            and re.fullmatch(r"(?:[0-9a-fA-F]{8}-[0-9a-fA-F]{16}|[0-9a-fA-F]{40})", cfg["device"])
            and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9 ._-]{0,119}", cfg["scheme"])):
        raise Blocked("ios_configuration", "Configure IOS_BUNDLE_IDENTIFIER, IOS_DEVELOPMENT_TEAM, IOS_DEVICE_UDID and IOS_SCHEME locally.")
    flag = env.get("IOS_ALLOW_PROVISIONING_UPDATES", "false")
    if flag not in ("true", "false"):
        raise ValueError("IOS_ALLOW_PROVISIONING_UPDATES must be true or false")
    cfg["provision"] = flag == "true"
    return cfg


def configured(project):
    """Could a build of this project run Xcode? Those builds are not isolated."""
    try:
        return bool(configuration(project))
    except ValueError:
        return False


def native_target(native):
    for suffix, flag in (("xcworkspace", "-workspace"), ("xcodeproj", "-project")):
        candidates = [p for p in native.glob("*." + suffix) if p.is_dir() and not p.is_symlink()]
        if len(candidates) == 1:
            return [flag, str(candidates[0])]
        if candidates:
            break
    raise Blocked("ios_target", "Expected exactly one Xcode workspace or project.")


def verify_app(runner, app, cfg):
    if not app.is_dir() or app.resolve() != app:
        raise ValueError("Expected a physical iPhone application bundle")
    info = plistlib.loads((app / "Info.plist").read_bytes())
    if info.get("CFBundleIdentifier") != cfg["bundle"] or "iPhoneOS" not in info.get("CFBundleSupportedPlatforms", []):
        raise ValueError("Wrong iOS bundle identifier or platform")
    runner.run(app.parent, ["codesign", "--verify", "--deep", "--strict", str(app)], "Verify signed iOS app")
    details = runner.text(app.parent, ["codesign", "-dv", "--verbose=4", str(app)],
                          "Verify Apple signing team", quiet=True, capture_stderr=True)
    if "TeamIdentifier=" + cfg["team"] not in details.splitlines():
        raise ValueError("Wrong Apple signing team")
    profile = app / "embedded.mobileprovision"
    if not profile.is_file():
        raise ValueError("Missing development provisioning profile")
    raw = runner.run(app.parent, ["security", "cms", "-D", "-i", str(profile)],
                     "Read provisioning profile", quiet=True, capture=True)
    p = plistlib.loads(raw)
    expiry = p.get("ExpirationDate")
    e = p.get("Entitlements", {})
    prefix, sep, pattern = e.get("application-identifier", "").partition(".")
    if (not isinstance(expiry, datetime) or expiry.replace(tzinfo=timezone.utc) <= datetime.now(timezone.utc)
            or cfg["team"] not in p.get("TeamIdentifier", [])
            or cfg["device"].lower() not in {d.lower() for d in p.get("ProvisionedDevices", [])}
            or e.get("get-task-allow") is not True or not sep
            or prefix not in p.get("ApplicationIdentifierPrefix", [])
            or not (pattern == cfg["bundle"] or pattern == "*" or
                    (pattern.endswith(".*") and cfg["bundle"].startswith(pattern[:-1])))):
        raise ValueError("The development profile does not authorize this bundle, team and iPhone")
    return {"bundle_identifier": cfg["bundle"], "team": cfg["team"], "device": cfg["device"],
            "version": info.get("CFBundleShortVersionString"), "build": info.get("CFBundleVersion")}


def preflight(runner, cwd, project):
    cfg = configuration(project)
    if sys.platform != "darwin":
        raise Blocked("ios_host", "Local iOS compilation requires macOS.")
    for name in ("xcodebuild", "xcrun", "security", "codesign", "ditto"):
        if not shutil.which(name, path=runner.env.get("PATH")):
            raise Blocked("ios_tool", "Missing " + name)
    runner.run(cwd, ["xcodebuild", "-version"], "Check full Xcode")
    identities = runner.text(cwd, ["security", "find-identity", "-v", "-p", "codesigning"],
                             "Check local development signing", quiet=True)
    if '"Apple Development:' not in identities:
        raise Blocked("ios_signing", "No valid Apple Development identity in the worker Keychain.")
    native = cwd if project["adapter"] == "ios" else cwd / "ios"
    if ((native / "Podfile").is_file() or project["adapter"] == "expo" and not native.exists()) and not shutil.which(
            "pod", path=runner.env.get("PATH")):
        raise Blocked("ios_pods", "Install CocoaPods locally.")
    return cfg


def build(runner, checkout, cwd, project, work, git, clean_source):
    cfg = preflight(runner, cwd, project)
    native = cwd if project["adapter"] == "ios" else cwd / "ios"
    if native.resolve() != native:
        raise ValueError("Native path cannot use symlinks")
    if project["adapter"] == "expo":
        conf = json.loads(runner.text(cwd, ["npx", "--no-install", "expo", "config", "--type", "public", "--json"],
                                      "Resolve Expo iOS configuration", quiet=True, project_code=True))
        if conf.get("ios", {}).get("bundleIdentifier") != cfg["bundle"]:
            raise Blocked("ios_bundle", "Set the approved ios.bundleIdentifier in the pinned Expo source.")
        if not git(runner, checkout, ["ls-files", "--", str(native.relative_to(checkout))], "Check tracked iOS files"):
            runner.run(cwd, ["npx", "--no-install", "expo", "prebuild", "--clean", "--platform", "ios", "--no-install"],
                       "Generate native iOS project", project_code=True)
    if not native.is_dir():
        raise Blocked("ios_target", "Native iOS directory is missing.")
    if (native / "Podfile").is_file():
        if not shutil.which("pod", path=runner.env.get("PATH")):
            raise Blocked("ios_pods", "Install CocoaPods locally.")
        # shortcut: pod and xcodebuild run without isolation because signing needs the Keychain and Xcode nests its
        # own sandbox. Close this when a native test proves a profile that signs.
        runner.run(native, ["pod", "install"], "Install iOS pods")
    derived = work / "derived"
    cmd = ["xcodebuild", *native_target(native), "-scheme", cfg["scheme"], "-configuration", "Release",
           "-destination", "id=" + cfg["device"], "-derivedDataPath", str(derived),
           "DEVELOPMENT_TEAM=" + cfg["team"], "CODE_SIGN_STYLE=Automatic",
           "CODE_SIGN_IDENTITY=Apple Development", "CODE_SIGNING_REQUIRED=YES", "CODE_SIGNING_ALLOWED=YES"]
    if cfg["provision"]:
        cmd += ["-allowProvisioningUpdates", "-allowProvisioningDeviceRegistration"]
    runner.run(native, [*cmd, "build"], "Build signed iPhone application locally")
    apps = [p for p in (derived / "Build/Products/Release-iphoneos").glob("*.app")
            if not p.is_symlink() and (p / "Info.plist").is_file()
            and plistlib.loads((p / "Info.plist").read_bytes()).get("CFBundleIdentifier") == cfg["bundle"]]
    if len(apps) != 1:
        raise ValueError("Expected one compiled iPhone app for the approved bundle")
    metadata = verify_app(runner, apps[0], cfg)
    clean_source()
    artifact = work / "ios-app.zip"
    runner.run(work, ["ditto", "-c", "-k", "--keepParent", str(apps[0]), str(artifact)], "Archive verified signed app")
    if not artifact.is_file() or artifact.is_symlink():
        raise ValueError("Signed artifact missing")
    return artifact, metadata


def install_request(db, project, data):
    from adm_artifacts import select, checked_path
    cfg = configuration(project)
    if data.get("approved") is not True or data.get("device") != cfg["device"]:
        raise ValueError("Approve the exact locally assigned iPhone")
    row = select(db, project["id"], data.get("artifact"))
    if row["kind"] != KIND or row["state"] != "success":
        raise ValueError("Select a verified iOS artifact from this project")
    meta = json.loads(row["metadata"])
    if any(meta.get(k) != cfg[v] for k, v in (("bundle_identifier", "bundle"), ("team", "team"), ("device", "device"))):
        raise ValueError("Artifact does not match the locally assigned iOS target")
    checked_path(row)
    return {"artifact": row["id"], "device": cfg["device"], "sha": row["sha"], "artifact_sha256": row["sha256"]}


def install(runner, project, request, work):
    from adm_artifacts import select, checked_path
    with database() as db:
        current = project_row(db, project["id"])
        expected = install_request(db, current, {**request, "approved": True})
        if any(expected[k] != request.get(k) for k in expected) or configuration(project) != configuration(current):
            raise ValueError("Local assignment, artifact or signing configuration changed")
        path = checked_path(select(db, project["id"], request["artifact"]))
    cfg = configuration(current)
    out = work / "extracted"
    out.mkdir(mode=0o700)
    runner.run(work, ["ditto", "-x", "-k", str(path), str(out)], "Extract recorded iOS artifact")
    apps = list(out.glob("*.app"))
    if len(apps) != 1:
        raise ValueError("Expected exactly one archived application")
    verify_app(runner, apps[0], cfg)
    runner.check()
    runner.run(work, ["xcrun", "devicectl", "device", "install", "app", "--device", cfg["device"], str(apps[0])],
               "Install verified application on assigned iPhone")
    return "Direct iPhone installation succeeded. No launch or publication performed."
