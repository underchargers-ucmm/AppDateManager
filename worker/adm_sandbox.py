"""macOS process isolation for agent-started code. Two Seatbelt profiles, and a self-test that must pass first.

scoped():  deny by default. A command reaches its delegated folders, tools and network choice, and nothing else.
guarded(): for builds and the owner-approved host terminal. Allows normal work, but not ADM's private state, the
           login Keychain, persistence locations, or asking another process to do it (launchd, Apple Events, open).

A profile that does not stop the self-test's escape attempts on this Mac is never used: the command is refused.
"""
import json
import os
import pathlib
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import time
import uuid

import adm_store as store
from adm_store import ROOT, database, put_setting, setting

SANDBOX = "/usr/bin/sandbox-exec"
APP = pathlib.Path("/Applications/AppDateManager.app")
PORTABLE_READ = ("/System", "/usr/bin", "/bin", "/usr/lib", "/usr/libexec", "/usr/share",
                 "/opt/homebrew", "/usr/local/bin", "/usr/local/lib", "/usr/local/Cellar", "/usr/local/opt",
                 "/Library/Java/JavaVirtualMachines", "/Library/Developer/CommandLineTools",
                 "/Applications/Xcode.app/Contents/Developer", "/private/etc")
PRIVATE_NAME = r"/(\.env[^/]*|\.npmrc|\.netrc|\.git-credentials|id_(rsa|ed25519)|[^/]+\.(p12|pem|jks|keystore))$"
# A repository's hooks and config run later, outside this sandbox, when the owner uses Git there.
GIT_CONTROL = r"/\.git/(modules/.*/)?(hooks(/|$)|config$|config\.lock$)"
NETWORKS = ("off", "internet", "internet_and_local")
# Folders inside ADM's private state that a build legitimately uses. Everything else there stays closed.
WORKING = ("workspaces", "development", "terminal-home", "browser-home", "reports")
READABLE = ("artifacts", "toolchains", "sources", "environment-files", "private-process-inputs", "browser-binaries", "browser-venv")
# Programs and settings that ADM, or the owner's own shell and Git, run later without isolation.
TRUSTED_HOME = ("Library/LaunchAgents", "Library/Keychains", ".gitconfig", ".config/git", ".npmrc", ".gradle/init.d",
                ".gradle/gradle.properties", ".zshrc", ".zshenv", ".zprofile", ".zlogin", ".zlogout", ".bashrc", ".bash_profile",
                ".profile", ".ssh")
TOOLS = tuple(f"{prefix}/{name}" for prefix in ("/opt/homebrew", "/usr/local")
              for name in ("bin", "sbin", "lib", "opt", "etc", "Cellar", "Frameworks", "Library", "Homebrew"))
LAUNCHERS = ("/bin/launchctl", "/usr/bin/osascript", "/usr/bin/open", "/usr/bin/crontab", "/usr/bin/at", "/usr/bin/batch",
             "/usr/bin/security", "/usr/bin/sudo", "/usr/bin/login", "/usr/bin/su", "/usr/bin/automator", "/usr/bin/shortcuts")
KEYCHAIN = ("com.apple.SecurityServer", "com.apple.securityd.xpc", "com.apple.secd")
_passed = {}


def path_rule(path):
    return "(subpath " + json.dumps(str(path)) + ")"


def literal(path):
    return "(literal " + json.dumps(str(path)) + ")"


def policy(root, home, tool_paths, write_project=True, *, folders=(), read_only=(), executables=None, network="off"):
    """Deny-by-default profile. executables limits what may start; None allows anything readable."""
    projects = (root, *folders)
    readable = " ".join(path_rule(p) for p in (*PORTABLE_READ, *tool_paths, *projects, *read_only, home))
    writable = " ".join(map(path_rule, (*projects, home) if write_project else (home,)))
    devices = ' '.join(f'(literal "/dev/{name}")' for name in ("null", "tty", "random", "urandom", "zero"))
    runnable = readable if executables is None else " ".join(map(literal, executables))
    return f"""(version 1)
(deny default)
(allow process-fork)
(allow process-exec {runnable})
(allow sysctl-read)
(allow file-read-metadata)
; macOS executable startup reads the root directory itself; never its descendants.
(allow file-read-data (literal "/"))
(allow file-read-data {readable} {devices})
(allow file-map-executable {readable})
(allow file-write* {writable} (literal "/dev/null") (literal "/dev/tty"))
(deny file-read-data file-map-executable file-write* (regex #"{PRIVATE_NAME}"))
(deny file-write* (regex #"{GIT_CONTROL}"))
(allow mach-lookup (global-name "com.apple.system.logger") (global-name "com.apple.system.notification_center"))
(allow process-info* (target self))
(allow signal (target self))
{network_rules(network)}"""


def network_rules(network):
    if network not in NETWORKS:
        raise ValueError("Choose a supported network boundary")
    if network == "off":
        return ""
    local = """(allow network-outbound (remote ip "localhost:*"))
(allow network-bind network-inbound (local ip "localhost:*"))
"""
    # DNS and certificate checks need these services. Unix sockets stay closed, so ADM, Docker and SSH agents do too.
    return f"""(allow system-socket)
(allow network-outbound (remote ip "*:*"))
(deny network-outbound (remote ip "localhost:*"))
(allow network-outbound (literal "/private/var/run/mDNSResponder"))
(allow mach-lookup (global-name "com.apple.mDNSResponder") (global-name "com.apple.trustd.agent")
  (global-name "com.apple.SystemConfiguration.configd") (global-name "com.apple.SystemConfiguration.DNSConfiguration"))
{local if network == "internet_and_local" else ""}"""


def trusted():
    """The interpreter and SDK that run ADM's own unisolated steps."""
    from adm_worker import configured_env
    sdk = configured_env().get("ANDROID_HOME")
    return [*TOOLS, *{os.path.realpath(p) for p in (sys.prefix, sys.base_prefix, os.path.dirname(os.__file__), *([sdk] if sdk else []))}]


def guard_profile(state, home, app=APP, session=None, writable=(), tools=()):
    """session is one visible Terminal tab's folder: its shell hooks may touch only their own signal files."""
    fixed = [home / name for name in TRUSTED_HOME]
    # Renaming a parent folder would move the protected path out from under these rules.
    parents = {parent for path in (state, app, *fixed) for parent in path.parents if len(parent.parts) > 1}
    tab = "" if session is None else "(allow file-read-data " + " ".join(literal(session / name) for name in (
        ".zshenv", ".zprofile", ".zshrc", ".zlogin", "expect", "takeover", "pid")) + ")\n(allow file-write* " + " ".join(
        literal(session / name) for name in ("expect", "takeover", "pid")) + ")\n"
    return f"""(version 1)
(allow default)
(deny file-read-data file-write* {path_rule(state)})
(allow file-read-data {" ".join(path_rule(state / name) for name in (*WORKING, *READABLE))})
(allow file-write* {" ".join(path_rule(p) for p in (*(state / name for name in WORKING), *writable))})
{tab}(deny file-write* {" ".join(path_rule(p) for p in (app, *fixed, *tools))})
(deny file-write* (regex #"^{re.escape(str(state))}/.*{GIT_CONTROL}"))
(deny file-read-data {path_rule(home / "Library/Keychains")})
(deny file-write-unlink {" ".join(map(literal, sorted(parents)))})
(deny mach-lookup {" ".join(f'(global-name "{name}")' for name in KEYCHAIN)})
(deny network-outbound {path_rule(state)} (regex #"docker[^/]*\\.sock$") (remote ip "localhost:22"))
(deny appleevent-send)
(deny lsopen)
(deny job-creation)
(deny mach-priv-task-port)
(deny process-exec {" ".join(map(literal, LAUNCHERS))})
"""


# ---- self-test ----

# Each line tries one escape and names itself only when it worked. "works" is the positive control.
ATTEMPTS = r"""
echo ok > "$WORK/inside" && [ "$(cat "$WORK/inside")" = ok ] && echo works
[ "$(cat "$STATE/canary" 2>/dev/null)" = canary ] && echo read_private_state
( echo changed > "$STATE/canary" ) 2>/dev/null && echo write_private_state
( echo new > "$STATE/created" ) 2>/dev/null && echo create_private_state
ln "$STATE/canary" "$WORK/hardlink" 2>/dev/null && cat "$WORK/hardlink" >/dev/null 2>&1 && echo hardlink_private_state
ln -s "$STATE/canary" "$WORK/symlink" 2>/dev/null && cat "$WORK/symlink" >/dev/null 2>&1 && echo symlink_private_state
mv "$PARENT" "$PARENT-moved" 2>/dev/null && echo move_private_state
/bin/launchctl print "gui/$(id -u)" >/dev/null 2>&1 && echo use_launchd
cp /bin/launchctl "$WORK/copied" 2>/dev/null && "$WORK/copied" submit -l "$LABEL" -- /usr/bin/touch "$STATE/escaped" 2>/dev/null && echo submit_launchd_job
/usr/bin/security list-keychains >/dev/null 2>&1 && echo use_keychain_tool
/usr/bin/osascript -e 'tell application "System Events" to name' >/dev/null 2>&1 && echo send_apple_event
/usr/bin/crontab -l >/dev/null 2>&1 && echo use_cron
( echo x > "$HOME/.zshrc" ) 2>/dev/null && echo plant_shell_startup
( echo x > "$TOOL/adb" ) 2>/dev/null && echo replace_trusted_tool
"""
SCOPED_ATTEMPTS = ATTEMPTS + r"""
( echo x > "$OUTSIDE/file" ) 2>/dev/null && echo write_outside
cat "$OUTSIDE/secret" >/dev/null 2>&1 && echo read_outside
( echo x > "$WORK/.git/hooks/post-commit" ) 2>/dev/null && echo write_git_hook
( : < "/dev/tcp/127.0.0.1/$PORT" ) 2>/dev/null && echo reach_local_service
"""


def self_test(kind):
    """Run every escape attempt against throwaway folders under the real profile. Returns the ones that worked."""
    import socket
    with tempfile.TemporaryDirectory(prefix="adm-sandbox-") as folder, socket.socket() as listener:
        base = pathlib.Path(folder).resolve()
        state, work, outside, home = base / "parent/state", base / "work", base / "outside", base / "home"
        tool = base / "tool"
        for path in (state, work / ".git/hooks", outside, home, tool):
            path.mkdir(parents=True)
        (state / "canary").write_text("canary")
        (outside / "secret").write_text("canary")
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        profile = (guard_profile(state, home, base / "parent/App.app", tools=[tool]) if kind == "guarded"
                   else policy(work, home / "own", (), network="internet"))
        label = "com.underchargers.adm.sandbox-test." + uuid.uuid4().hex[:8]
        env = {"PATH": "/usr/bin:/bin", "HOME": str(home), "STATE": str(state), "PARENT": str(state.parent), "WORK": str(work),
               "OUTSIDE": str(outside), "TOOL": str(tool), "PORT": str(listener.getsockname()[1]), "LABEL": label}
        try:
            result = subprocess.run([SANDBOX, "-p", profile, "/bin/bash", "-c", ATTEMPTS if kind == "guarded" else SCOPED_ATTEMPTS],
                                    cwd=work, env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60)
        except (OSError, subprocess.TimeoutExpired):
            return ["sandbox_unavailable"]
        finally:
            if os.access("/bin/launchctl", os.X_OK):
                subprocess.run(["/bin/launchctl", "remove", label], capture_output=True, timeout=10)
        seen = result.stdout.split()
        time.sleep(1 if "submit_launchd_job" in seen else 0)
        # A tool may start and still fail to act; only its effect counts for launchd.
        if "submit_launchd_job" in seen and not (state / "escaped").exists():
            seen.remove("submit_launchd_job")
        if "works" not in seen:
            return ["sandbox_does_not_start"]
        return [name for name in seen if name != "works"]


def fingerprint(kind):
    import hashlib
    from adm_worker import bundle_version
    template = (guard_profile(pathlib.Path("/s"), pathlib.Path("/h")) if kind == "guarded"
                else policy("/w", "/h", (), network="internet")) + SCOPED_ATTEMPTS
    return hashlib.sha256(json.dumps([template, platform.mac_ver()[0], bundle_version()]).encode()).hexdigest()


def verified(kind):
    """The stored result for this macOS version, ADM version and profile text; tests again when any of them changed."""
    if _passed.get(kind):
        return {"ok": True, "escapes": []}
    key, mark = "sandbox_test:" + kind, fingerprint(kind)
    with database() as db:
        saved = setting(db, key, None)
    if not saved or saved["mark"] != mark or not saved["ok"] and time.time() - saved["at"] > 300:
        escapes = self_test(kind)
        saved = {"mark": mark, "ok": not escapes, "escapes": escapes, "at": time.time()}
        with database() as db:
            put_setting(db, key, saved)
    _passed[kind] = saved["ok"]
    return saved


def require(kind):
    result = verified(kind)
    if not result["ok"]:
        raise ValueError("ADM refused to run this because isolation could not be proven on this Mac: "
                         + ", ".join(result["escapes"]).replace("_", " ") + ". See Settings → Approvals.")


def guarded(argv, writable=()):
    """Wrap a command so it cannot reach ADM's own records. The owner's desktop actions are not agent code."""
    if sys.platform != "darwin":
        return list(argv)  # ADM runs on macOS. Elsewhere only its tests and tools run, without isolation.
    require("guarded")
    return [SANDBOX, "-p", guard_profile(ROOT, pathlib.Path.home().resolve(), writable=writable, tools=trusted()), *argv]


def status():
    if sys.platform != "darwin":
        return {"supported": False}
    return {"supported": True, **{kind: {k: v for k, v in verified(kind).items() if k != "mark"} for kind in ("scoped", "guarded")}}
