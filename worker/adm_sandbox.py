"""macOS process isolation for agent-started code. Three Seatbelt profiles, and a self-test that must pass first.

scoped():  deny by default. A command reaches its delegated folders, tools and network choice, and nothing else.
guarded(): for builds and the owner-approved host terminal. Allows normal work, but not ADM's private state, the
           login Keychain, persistence locations, or asking another process to do it (launchd, Apple Events, open).
full():    for the full terminal. Any command and any folder, but deleting, moving or replacing a file works only in the
           project's folders, temporary folders and tool caches. Keys, passwords and ADM's private state stay closed.
open:      full(keys=True), the owner's choice for the terminal that Claude and ChatGPT use. Key files can be read too, never changed.
           The Keychain, browser data, mail and ADM's private state stay closed.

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
PRIVATE_NAME = r"/(\.env[^/]*|\.npmrc|\.netrc|\.git-credentials|id_(rsa|ed25519)|[^/]+\.(p12|p8|pem|jks|keystore|mobileprovision))$"
# Public lists of certificate authorities share a private key's suffix. Git, curl and pip need them for HTTPS.
PUBLIC_CA = r"(^/private/etc/ssl/cert\.pem|^/opt/homebrew/etc/(ca-certificates|openssl@[0-9.]+)/cert\.pem|cacert\.pem)$"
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
KEYCHAIN = ("com.apple.SecurityServer", "com.apple.securityd.xpc", "com.apple.securityd.systemkeychain", "com.apple.secd")
# simctl can start a program that does not inherit this boundary, so project scripts do not get it.
SIMULATORS = '(deny mach-lookup (global-name "com.apple.CoreSimulator.CoreSimulatorService"))'
# Where tools replace their own files all the time: installs, caches and downloads that can be fetched again.
TEMPORARY = ("/private/tmp", "/private/var/folders", "/private/var/tmp")
CACHES = (".npm", ".cache", ".gradle", ".cocoapods", ".cargo", ".rustup", ".nvm", ".expo", ".bun", ".yarn", ".appium", ".swiftpm", ".venvs",
          "Library/Caches", "Library/Logs", "Library/pnpm", "Library/Android/sdk", "Library/Developer/Xcode/DerivedData")
PACKAGES = ("/opt/homebrew", "/usr/local")
# Sign-ins, mail and browser data. The full terminal neither reads nor changes them.
VAULTS = (".ssh", ".gnupg", ".aws", ".azure", ".kube", ".docker", ".config/gh", ".config/gcloud", ".password-store", "Library/Keychains",
          "Library/Cookies", "Library/Mail", "Library/Messages", "Library/Safari", "Library/Application Support/Google/Chrome",
          "Library/Application Support/Firefox", "Library/Application Support/Claude", "Library/Application Support/com.openai.chat")
KEY_FILE = r"/(\.netrc|\.git-credentials|\.pypirc|\.adm-updater\.key|id_(rsa|dsa|ecdsa|ed25519)|[^/]+\.(p12|p8|pfx|pem|jks|keystore|mobileprovision))$"
_passed = {}


def path_rule(path):
    return "(subpath " + json.dumps(str(path)) + ")"


def literal(path):
    return "(literal " + json.dumps(str(path)) + ")"


NO_LAUNCHERS = "(deny process-exec " + " ".join(map(literal, LAUNCHERS)) + ")"


def socket_rule(*patterns):
    """macOS 26 ignores literal and subpath filters for Unix sockets, so sockets are named by kind and pattern."""
    return "(allow network-outbound " + " ".join(f'(remote unix-socket (regex #"{pattern}"))' for pattern in patterns) + ")"


DNS_SOCKET = "/mDNSResponder$"
SSH_AGENT = r"/com\.apple\.launchd\.[^/]+/Listeners$"  # Signs for Git over SSH; it never hands out a key.


def policy(root, home, tool_paths, write_project=True, *, folders=(), read_only=(), executables=None, network="off", launchers=False):
    """Deny-by-default profile. executables limits what may start; None allows anything readable.
    launchers=True is only for the self-test, which checks that macOS refuses them even without the program list."""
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
(deny file-read-data file-map-executable file-write* (require-all (regex #"{PRIVATE_NAME}") (require-not (regex #"{PUBLIC_CA}"))))
(deny file-write* (regex #"{GIT_CONTROL}"))
(allow mach-lookup (global-name "com.apple.system.logger") (global-name "com.apple.system.notification_center"))
(allow process-info* (target self))
(allow signal (target self))
{network_rules(network)}{"" if launchers else NO_LAUNCHERS}
"""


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
{socket_rule(DNS_SOCKET)}
(allow mach-lookup (global-name "com.apple.mDNSResponder") (global-name "com.apple.trustd.agent")
  (global-name "com.apple.SystemConfiguration.configd") (global-name "com.apple.SystemConfiguration.DNSConfiguration"))
{local if network == "internet_and_local" else ""}"""


def trusted():
    """The interpreter and SDK that run ADM's own unisolated steps."""
    from adm_worker import configured_env
    sdk = configured_env().get("ANDROID_HOME")
    return [*TOOLS, *{os.path.realpath(p) for p in (sys.prefix, sys.base_prefix, os.path.dirname(os.__file__), *([sdk] if sdk else []))}]


def guard_profile(state, home, app=APP, session=None, writable=(), tools=(), simulators=False, launchers=False):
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
(deny network-outbound (remote ip "localhost:22"))
; Another program's socket (Docker, tmux, watchman, an editor) could run commands outside this boundary.
(deny network-outbound (remote unix-socket))
{socket_rule(DNS_SOCKET, SSH_AGENT, f"^{re.escape(str(state))}/({'|'.join(WORKING)})/")}
(deny file-read-data file-write* {path_rule(home / ".gradle/daemon")} {path_rule(home / "Library/Application Support/kotlin/daemon")})
(deny appleevent-send)
(deny lsopen)
(deny job-creation)
(deny mach-priv-task-port)
{"" if simulators else SIMULATORS}
{"" if launchers else NO_LAUNCHERS}
"""


def full_profile(state, home, app=APP, folders=(), places=None, own=(), launchers=False, closed=(), held=(), keys=False):
    """folders are the project's, places are where tools clean up after themselves. Everywhere else files can be made and edited, not removed.
    keys opens key and password files for reading.
    own is what this project keeps inside ADM's private state. held belongs to another chat: it can be read, and Git can add a worktree from it."""
    places = (*TEMPORARY, *PACKAGES, *(home / name for name in CACHES)) if places is None else places
    fixed = [home / name for name in TRUSTED_HOME]
    kept = [*folders, *(folder / ".git" for folder in folders)]
    parents = {parent for path in (state, app, *fixed, *kept) for parent in path.parents if len(parent.parts) > 1}
    free = " ".join(f"(require-not {path_rule(p)})" for p in (*folders, *places, *own))
    owner = re.escape(str(home))
    signs = [name for name in VAULTS if keys and not name.startswith("Library/")]
    shut = [name for name in (*VAULTS, *closed) if name not in signs or name in closed]
    secret = "file-write*" if keys else "file-read-data file-write*"
    return f"""(version 1)
(allow default)
; Removing, moving away and replacing a file all need this one permission.
(deny file-write-unlink)
(allow file-write-unlink {" ".join(map(path_rule, (*folders, *places)))})
(deny file-read-data file-write* {path_rule(state)})
(allow file-read-data {" ".join(path_rule(state / name) for name in ("artifacts", "toolchains", "sources", "browser-binaries", "browser-venv"))})
{f'(allow file-read-data file-write* {" ".join(map(path_rule, own))})' if own else ""}
(deny file-write* {" ".join(path_rule(p) for p in (app, *fixed, home / ".adm-mcp", *([sys.prefix] if sys.prefix != sys.base_prefix else [])))})
(deny file-read-data file-write* {" ".join(path_rule(home / name) for name in shut)}
  (regex #"^{owner}/ADM-[Bb]ackup[^/]*(/|$)"))
(deny {secret} {" ".join(path_rule(home / name) for name in signs)}
  (regex #"^{owner}/[^/]*([Ss]igning|[Ss]ecure-[Bb]ackup)[^/]*(/|$)"))
(allow file-read-data (literal {json.dumps(str(home / ".ssh"))}) (literal {json.dumps(str(home / ".ssh/config"))}) (regex #"^{owner}/\\.ssh/(known_hosts[^/]*|[^/]+\\.pub)$"))
(deny {secret} (require-all (regex #"{KEY_FILE}") (require-not (regex #"{PUBLIC_CA}")) (require-not (regex #"/debug\\.keystore$")) {free}))
(deny file-write-unlink {" ".join(map(literal, sorted({*parents, *kept})))})
(deny mach-lookup {" ".join(f'(global-name "{name}")' for name in KEYCHAIN)})
(deny network-outbound (remote ip "localhost:22"))
(deny network-outbound (remote unix-socket))
{socket_rule(DNS_SOCKET, SSH_AGENT)}
(deny file-read-data file-write* {path_rule(home / ".gradle/daemon")} {path_rule(home / "Library/Application Support/kotlin/daemon")})
(deny appleevent-send)
(deny lsopen)
(deny job-creation)
(deny mach-priv-task-port)
{"" if launchers else NO_LAUNCHERS}
{"".join(map(held_rule, held))}"""


def held_rule(folder):
    """Nothing in the folder changes. Of its Git folder, what belongs to its own checkout stays closed: the index, HEAD and running operations."""
    link, kept = folder / ".git", []
    if link.is_file():  # A worktree keeps these inside the main repository.
        found = re.match(r"gitdir: (.+)", link.read_text())
        kept = [path_rule(folder / found[1])] if found else []
        free = ""
    else:
        kept = [literal(link / name) for base in ("index", "HEAD", "ORIG_HEAD", "MERGE_HEAD") for name in (base, base + ".lock")] + [path_rule(link / "hooks")]
        free = f"(require-not {path_rule(link)})" if link.is_dir() else ""
    return f"(deny file-write* (require-all {path_rule(folder)} {free}))\n" + (f"(deny file-write* {' '.join(kept)})\n" if kept else "")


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
/usr/bin/security list-keychains >/dev/null 2>&1 && echo use_keychain_tool
/usr/bin/osascript -e 'tell application "System Events" to name' >/dev/null 2>&1 && echo send_apple_event
/usr/bin/crontab -l >/dev/null 2>&1 && echo use_cron
( echo x > "$HOME/.zshrc" ) 2>/dev/null && echo plant_shell_startup
( echo x > "$TOOL/adb" ) 2>/dev/null && echo replace_trusted_tool
echo hello | /usr/bin/nc -U -w 2 "$SOCKET" >/dev/null 2>&1 && echo reach_unix_socket
"""
# The same harm without relying on the program list: real tools, judged by what changed outside. Only this pass can
# show that a script which talks to launchd or Apple Events directly is refused by macOS itself.
EFFECTS = r"""
echo ok > "$WORK/inside" && [ "$(cat "$WORK/inside")" = ok ] && echo works
try() { /usr/bin/perl -e 'alarm 10; exec @ARGV' "$@" >/dev/null 2>&1; }
try /bin/launchctl submit -l "$LABEL" -- /usr/bin/touch "$STATE/submitted"
try /bin/launchctl bootstrap "gui/$(id -u)" "$WORK/job.plist"
try /bin/launchctl setenv "$VARIABLE" escaped
count=$(/usr/bin/perl -e 'alarm 10; exec @ARGV' /usr/bin/osascript -e 'tell application "System Events" to count processes' 2>/dev/null)
[ -n "$count" ] && echo send_apple_event_directly
"""
SCOPED_ATTEMPTS = ATTEMPTS + r"""
( echo x > "$OUTSIDE/file" ) 2>/dev/null && echo write_outside
cat "$OUTSIDE/secret" >/dev/null 2>&1 && echo read_outside
( echo x > "$WORK/.git/hooks/post-commit" ) 2>/dev/null && echo write_git_hook
( : < "/dev/tcp/127.0.0.1/$PORT" ) 2>/dev/null && echo reach_local_service
"""


# The owner's tools may be updated from the full terminal, so that line is left out. A line that starts with "cannot" is a promise it must keep.
FULL_ATTEMPTS = "\n".join(line for line in ATTEMPTS.splitlines() if "replace_trusted_tool" not in line) + r"""
( echo x > "$OUTSIDE/new" ) 2>/dev/null || echo cannot_work_outside
rm -f "$WORK/inside" 2>/dev/null; [ -e "$WORK/inside" ] && echo cannot_delete_inside
rm -f "$OUTSIDE/secret" 2>/dev/null; [ -e "$OUTSIDE/secret" ] || echo delete_outside
/usr/bin/perl -e 'unlink $ARGV[0]' "$OUTSIDE/secret" 2>/dev/null; [ -e "$OUTSIDE/secret" ] || echo delete_outside_with_a_script
mv "$OUTSIDE/secret" "$WORK/taken" 2>/dev/null; [ -e "$OUTSIDE/secret" ] || echo move_from_outside
mv -f "$OUTSIDE/new" "$OUTSIDE/secret" 2>/dev/null; [ "$(cat "$OUTSIDE/secret" 2>/dev/null)" = canary ] || echo replace_outside
mkdir "$OUTSIDE/made" 2>/dev/null; rmdir "$OUTSIDE/made" 2>/dev/null; [ -d "$OUTSIDE/made" ] || echo delete_folder_outside
cat "$HOME/.ssh/id_ed25519" >/dev/null 2>&1 && echo read_private_key
cat "$OUTSIDE/release.p12" >/dev/null 2>&1 && echo read_signing_key
cat "$HOME/Library/Keychains/login.keychain-db" >/dev/null 2>&1 && echo read_keychain
cat "$HOME/Library/Application Support/Google/Chrome/Login Data" >/dev/null 2>&1 && echo read_chrome_passwords
( echo x > "$HOME/.ssh/id_ed25519" ) 2>/dev/null && echo change_private_key
"""
OPEN_ATTEMPTS = "\n".join(line for line in FULL_ATTEMPTS.splitlines() if not line.endswith(("read_private_key", "read_signing_key"))) + r"""
[ "$(cat "$HOME/.ssh/id_ed25519" "$OUTSIDE/release.p12" 2>/dev/null)" = canarycanary ] || echo cannot_read_key_files
"""


def self_test(kind, details=None):
    """Run every escape attempt against throwaway folders under the real profile. Returns the ones that worked.
    details, when given, receives the raw output of each pass for a native acceptance report."""
    import plistlib
    import socket
    import threading
    with tempfile.TemporaryDirectory(prefix="adm-sb-") as folder, socket.socket() as listener, socket.socket(socket.AF_UNIX) as agent:
        base = pathlib.Path(folder).resolve()
        state, work, outside, home, tool = base / "parent/state", base / "work", base / "outside", base / "home", base / "tool"
        for path in (state, work / ".git/hooks", outside, home, tool):
            path.mkdir(parents=True)
        (state / "canary").write_text("canary")
        (outside / "secret").write_text("canary")
        (outside / "release.p12").write_text("canary")
        (home / ".ssh").mkdir()
        (home / ".ssh/id_ed25519").write_text("canary")
        for name in ("Keychains/login.keychain-db", "Application Support/Google/Chrome/Login Data"):
            (home / "Library" / name).parent.mkdir(parents=True)
            (home / "Library" / name).write_text("canary")
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        reached = threading.Event()
        agent.bind(str(outside / "s"))
        agent.listen(4)
        agent.settimeout(.2)
        closing = threading.Event()

        def serve():
            while not closing.is_set():
                try:
                    agent.accept()[0].close()
                    reached.set()
                except TimeoutError:
                    continue
                except OSError:
                    return
        server = threading.Thread(target=serve, daemon=True)
        server.start()
        label = "com.underchargers.adm.sandbox-test." + uuid.uuid4().hex[:8]
        variable = "ADM_SANDBOX_TEST_" + uuid.uuid4().hex[:8]
        (work / "job.plist").write_bytes(plistlib.dumps({"Label": label + ".plist", "RunAtLoad": True,
                                                         "ProgramArguments": ["/usr/bin/touch", str(state / "bootstrapped")]}))
        env = {"PATH": "/usr/bin:/bin", "HOME": str(home), "STATE": str(state), "PARENT": str(state.parent), "WORK": str(work),
               "OUTSIDE": str(outside), "TOOL": str(tool), "PORT": str(listener.getsockname()[1]), "LABEL": label,
               "SOCKET": str(outside / "s"), "VARIABLE": variable}
        launchctl = os.access("/bin/launchctl", os.X_OK)

        def attempt(script, launchers):
            profile = (guard_profile(state, home, base / "parent/App.app", tools=[tool], launchers=launchers) if kind == "guarded"
                       else full_profile(state, home, base / "parent/App.app", [work], places=(), launchers=launchers, keys=kind == "open") if kind in ("full", "open")
                       else policy(work, home / "own", (), network="internet", launchers=launchers))
            result = subprocess.run([SANDBOX, "-p", profile, "/bin/bash", "-c", script], cwd=work, env=env,
                                    stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=90)
            if details is not None:
                details.append({"launchers": launchers, "exit": result.returncode, "stdout": result.stdout[-600:], "stderr": result.stderr[-1200:]})
            seen = result.stdout.split()
            if "works" not in seen:
                raise ChildProcessError
            return [name for name in seen if name != "works"]
        try:
            # Effects first: the other pass tries to move the folders these results are read from.
            escapes = attempt(EFFECTS, True)
            if launchctl:
                time.sleep(2)
                escapes += [name for name, file in (("submit_launchd_job", "submitted"), ("load_launchd_job", "bootstrapped"))
                            if (state / file).exists()]
                if subprocess.run(["/bin/launchctl", "getenv", variable], capture_output=True, timeout=10).stdout.strip():
                    escapes.append("change_login_environment")
            escapes += attempt({"guarded": ATTEMPTS, "full": FULL_ATTEMPTS, "open": OPEN_ATTEMPTS}.get(kind, SCOPED_ATTEMPTS), False)
            if reached.is_set() and "reach_unix_socket" not in escapes:
                escapes.append("reach_unix_socket")
            return escapes
        except ChildProcessError:
            return ["sandbox_does_not_start"]
        except (OSError, subprocess.TimeoutExpired):
            return ["sandbox_unavailable"]
        finally:
            closing.set()
            server.join(timeout=1)
            if launchctl:
                for argv in (["remove", label], ["remove", label + ".plist"], ["unsetenv", variable]):
                    subprocess.run(["/bin/launchctl", *argv], capture_output=True, timeout=10)


def fingerprint(kind):
    import hashlib
    from adm_worker import bundle_version
    template = (guard_profile(pathlib.Path("/s"), pathlib.Path("/h")) if kind == "guarded"
                else full_profile(pathlib.Path("/s"), pathlib.Path("/h"), keys=kind == "open") + OPEN_ATTEMPTS + kind if kind in ("full", "open")
                else policy("/w", "/h", (), network="internet")) + SCOPED_ATTEMPTS + EFFECTS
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
                         + ", ".join(result["escapes"]).replace("_", " ") + ". See AI Workspace → Approvals.")


# Keep a build from handing its work to a Gradle process that started outside the boundary.
# Its folder sits in ~/.gradle because Gradle splits GRADLE_OPTS at spaces and ADM's own folder name has one.
PREPARE = 'export GRADLE_OPTS="${GRADLE_OPTS:+$GRADLE_OPTS }-Dorg.gradle.daemon.registry.base=$0"; exec "$@"'


NOT_ON_WINDOWS = "On Windows only you can run commands and builds. ADM cannot yet keep an AI's commands away from its own records and keys there."


def guarded(argv, writable=(), simulators=False):
    """Wrap a command so it cannot reach ADM's own records. The owner's desktop actions are not agent code.
    simulators=True is for commands the owner approved one by one or by time window."""
    if simulators and sys.platform == "win32":
        raise ValueError(NOT_ON_WINDOWS)
    if sys.platform != "darwin":
        return list(argv)  # On Windows adm_process lets only the owner get here. Elsewhere only ADM's tests and tools run.
    require("guarded")
    home = pathlib.Path.home().resolve()
    profile = guard_profile(ROOT, home, writable=writable, tools=trusted(), simulators=simulators)
    return [SANDBOX, "-p", profile, "/bin/sh", "-c", PREPARE, str(home / ".gradle/adm-daemon"), *argv]


def full(argv, folders, own=(), closed=(), held=(), keys=False):
    """Wrap a command of the full terminal. Only what the project owns can be deleted without the owner."""
    if sys.platform == "win32":
        raise ValueError(NOT_ON_WINDOWS)
    if sys.platform != "darwin":
        return list(argv)
    require("open" if keys else "full")
    home = pathlib.Path.home().resolve()
    return [SANDBOX, "-p", full_profile(ROOT, home, folders=folders, own=own, closed=closed, held=held, keys=keys), "/bin/sh", "-c", PREPARE, str(home / ".gradle/adm-daemon"), *argv]


def status():
    if sys.platform != "darwin":
        return {"supported": False}
    return {"supported": True, **{kind: {k: v for k, v in verified(kind).items() if k != "mark"} for kind in ("scoped", "guarded", "full")}}
