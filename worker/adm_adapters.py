"""Default adapter commands and their shared artifact contract."""
from pathlib import Path

from adm_store import contained

HERE = Path(__file__).resolve().parent
ANDROID = {"expo", "react-native", "android", "flutter"}
DEFAULTS = {
    "flutter": ["flutter", "build", "apk", "--release"],
    "web": ["npm", "run", "build"],
    "rust": ["cargo", "build", "--release"],
    "electron": ["npm", "run", "dist"],
}

def build_plan(runner, checkout, cwd, project, kind):
    adapter, commands = project["adapter"], project["commands"]
    if commands["build"]:
        if not project["artifacts"]:
            raise ValueError("List the expected artifact paths for a custom build command")
        return cwd, commands["build"], project["artifacts"]
    if adapter in ("expo", "react-native", "android"):
        native = cwd if adapter == "android" else contained(cwd, "android")
        wrapper = native / "gradlew"
        if not wrapper.is_file():
            raise ValueError("Gradle wrapper is missing. Expo projects without android/ need generated native files.")
        task = ":app:bundleRelease" if kind == "aab" else ":app:assembleRelease"
        args = [str(wrapper), task, "--console=plain"]
        if project["android"]["keystore"]:
            args += ["--init-script", str(HERE / "adm-signing.gradle")]
        fallback = ("app/build/outputs/bundle/release/app-release.aab" if kind == "aab"
                    else "app/build/outputs/apk/release/app-release.apk")
        outputs = project["artifacts"] or [str((native / fallback).relative_to(checkout))]
        return native, args, outputs
    if adapter == "ios":
        raise ValueError("Set an xcodebuild command and artifact paths for your workspace and signing scheme")
    if adapter == "flutter" and kind == "aab":
        return cwd, ["flutter", "build", "appbundle", "--release"], project["artifacts"] or [
            str((cwd / "build/app/outputs/bundle/release/app-release.aab").relative_to(checkout))]
    args = DEFAULTS.get(adapter)
    if not args or not project["artifacts"]:
        raise ValueError("Set a build command and artifact paths for this project")
    return cwd, args, project["artifacts"]
