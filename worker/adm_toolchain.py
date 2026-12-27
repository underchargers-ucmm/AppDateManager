"""Install checksum-pinned Node releases in ADM's private toolchain directory."""
import hashlib
import json
import os
import pathlib
import platform
import re
import shutil
import stat
import subprocess
import sys
import tarfile
import urllib.error
import urllib.request

if __name__ == "__main__":  # Cache files would break the signature of the installed app.
    sys.dont_write_bytecode = True

from adm_preflight import Blocked
from adm_process import Cancelled, Failed
from adm_remote import revision
from adm_store import ROOT, database, encode

# https://nodejs.org/dist/v<version>/SHASUMS256.txt
RELEASES = {
    "22.23.5": {
        "darwin-arm64": "e7131995759b61a0170b646010d2ad35a5d37b4cb0d471f3e8317eac6f742f3d",
        "darwin-x64": "c53383238206b9ae4db23c5d8a63645e2e753bec8ab51a49cc81939aa64e9422",
        "linux-arm64": "8bd3dc69eee8f3f226315a80d7d1d4faccf217a4c8fae500168ac2e38f3bdba3",
        "linux-x64": "c54118104acc524633b5abe106bbf44a53126ec8b4e5fa105cb92b5d7de8a1a1",
    },
    "24.22.3": {
        "darwin-arm64": "ff6e17d4874b76d272212b908cc020d6e815fba5a6c7eaaa06add725840307fd",
        "darwin-x64": "977614af0504c81045e7fd85596dbca0e5f951b96681516dadafedcca8c447f7",
        "linux-arm64": "261af2af250dfd7e9f25cf151d1b2713a0adf8f10a9ad116c4947f68627affe8",
        "linux-x64": "061ec3e3062115705b56b51fa9cc330ab50d34b6969387d4e4b1a50c6809acc2",
    },
}
VERSION = re.compile(r"v[0-9]{1,3}(?:\.[0-9]{1,5}){2}")
NETWORK_ENV = {"HTTPS_PROXY", "https_proxy", "NO_PROXY", "no_proxy", "SSL_CERT_FILE", "SSL_CERT_DIR"}


def target():
    arch = {"arm64": "arm64", "aarch64": "arm64", "x86_64": "x64"}.get(platform.machine())
    if arch and sys.platform in {"darwin", "linux"}:
        return f"{sys.platform}-{arch}"
    return None


def install_env():
    return {**{key: os.environ[key] for key in NETWORK_ENV if key in os.environ},
            "PATH": "/usr/bin:/bin:/usr/sbin:/sbin", "PYTHONDONTWRITEBYTECODE": "1"}


def binaries(version):
    host = target()
    if not version or not host:
        return None
    directory = ROOT / "toolchains" / "node" / f"{version}-{host}" / "bin"
    if directory.resolve() != directory:
        return None
    for name in ("node", "npm", "npx"):
        path = directory / name
        if not path.resolve().is_relative_to(directory.parent) or not path.is_file() or not os.access(path, os.X_OK):
            return None
    return directory


def environment(base, project):
    selected = binaries(project.get("node_version"))
    if not selected:
        return base
    return {**base, "PATH": os.pathsep.join((str(selected), base["PATH"]))}


def require_selected(runner, cwd, project):
    version = project.get("node_version")
    if not version:
        return
    selected = binaries(version)
    if selected:
        try:
            if runner.text(cwd, [str(selected / "node"), "--version"], "Verify managed Node", quiet=True) == f"v{version}":
                return
        except Failed:
            runner.check()
    raise Blocked("managed_node", f"Install the selected ADM Node {version} release before running this project.")


def config(db, project):
    row = db.execute("SELECT config FROM projects WHERE id=?", (project,)).fetchone()
    if row is None:
        raise ValueError("Project not found")
    return row["config"]


def status(project, env):
    with database() as db:
        saved = config(db, project)
    active = None
    executable = shutil.which("node", path=env["PATH"])
    if executable:
        try:
            result = subprocess.run([executable, "--version"], cwd=ROOT, env=env, stdout=subprocess.PIPE,
                                    stderr=subprocess.DEVNULL, timeout=4, text=True, errors="replace")
            value = result.stdout.strip()
            if result.returncode == 0 and VERSION.fullmatch(value):
                active = value[1:]
        except (OSError, subprocess.TimeoutExpired):
            pass
    host = target()
    return {"revision": revision(saved), "selected": json.loads(saved).get("node_version") or None,
            "effective": active, "platform": host, "releases": [
                {"version": version, "installed": bool(binaries(version))}
                for version, platforms in RELEASES.items() if host in platforms
            ]}


def request(db, project, data):
    version = data.get("version")
    if not isinstance(version, str) or target() not in RELEASES.get(version, {}):
        raise ValueError("Select a checksum-pinned Node release for this host")
    expected = revision(config(db, project))
    if expected != data.get("expected_revision"):
        raise ValueError("Project configuration changed. Refresh toolchain status before installing.")
    return {"version": version, "revision": expected}


def run(runner, cwd, job, options):
    version = options["version"]
    with database() as db:
        if revision(config(db, job["project"])) != options["revision"]:
            raise ValueError("Project configuration changed before the Node installation started.")
    runner.env = {**install_env(), "ADM_DATA_DIR": str(ROOT)}
    runner.run(cwd, [sys.executable, str(pathlib.Path(__file__).resolve()), version],
               f"Install and verify managed Node {version}")
    runner.check()
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        saved = config(db, job["project"])
        if db.execute("SELECT cancel FROM jobs WHERE id=?", (job["id"],)).fetchone()["cancel"]:
            raise Cancelled("Cancelled before selecting the installed Node version")
        if revision(saved) != options["revision"]:
            raise ValueError("Node was installed. Refresh toolchain status to select it after the project configuration change.")
        project = json.loads(saved)
        project["node_version"] = version
        db.execute("UPDATE projects SET config=? WHERE id=?", (encode(project), job["project"]))
    return f"Verified Node {version}, npm and npx. Selected Node {version} for this project."


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def download(url, output, expected):
    reader = urllib.request.build_opener(NoRedirect())
    checksum = hashlib.sha256()
    remaining = 96 * 1024**2
    try:
        with reader.open(url, timeout=25) as response, output.open("xb") as file:
            for chunk in iter(lambda: response.read(256 * 1024), b""):
                remaining -= len(chunk)
                if remaining < 0:
                    raise ValueError("Node archive exceeds the download limit.")
                checksum.update(chunk)
                file.write(chunk)
    except (urllib.error.URLError, TimeoutError):
        raise ValueError("The official Node archive could not be downloaded. Retry after checking connectivity.") from None
    if checksum.hexdigest() != expected:
        raise ValueError("Node archive did not match its pinned checksum.")


def extract(source, directory, stem):
    total = 0
    links = []
    root = directory / stem
    with tarfile.open(source, "r:gz") as archive:
        for count, entry in enumerate(archive, start=1):
            path = pathlib.PurePosixPath(entry.name)
            total += entry.size
            if (count > 40_000 or total > 512 * 1024**2 or path.is_absolute() or ".." in path.parts
                    or not path.parts or path.parts[0] != stem):
                raise ValueError("Node archive exceeds extraction limits or has an invalid path.")
            output = directory.joinpath(*path.parts)
            output.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            if entry.isdir():
                output.mkdir(exist_ok=True, mode=0o700)
            elif entry.isreg():
                with archive.extractfile(entry) as content, output.open("xb") as file:
                    shutil.copyfileobj(content, file, 256 * 1024)
                output.chmod(0o700 if entry.mode & 0o111 else 0o600)
            elif entry.issym():
                links.append((output, entry.linkname))
            else:
                raise ValueError("Node archive contains an unsupported entry.")
    for output, name in links:
        link = pathlib.PurePosixPath(name)
        resolved = (output.parent / link).resolve()
        if link.is_absolute() or not resolved.is_relative_to(root) or not resolved.is_file():
            raise ValueError("Node archive contains an invalid link.")
        output.symlink_to(link)
    return root


def verify(directory, version):
    env = install_env()
    env["PATH"] = str(directory) + os.pathsep + env["PATH"]
    for tool, expected in (("node", "v" + version), ("npm", None), ("npx", None)):
        result = subprocess.run([str(directory / tool), "--version"], cwd=directory, env=env,
                                capture_output=True, timeout=12, text=True, errors="replace")
        value = result.stdout.strip()
        valid = value == expected if expected else bool(VERSION.fullmatch("v" + value))
        if result.returncode or not valid:
            raise ValueError(f"Installed {tool} failed version verification.")


def install(version):
    host = target()
    expected = RELEASES.get(version, {}).get(host)
    if not expected:
        raise ValueError("Unsupported Node release for this host.")
    base = ROOT / "toolchains" / "node"
    if base.resolve() != base:
        raise ValueError("ADM's toolchain directory must be inside its private data directory.")
    base.mkdir(parents=True, exist_ok=True, mode=0o700)
    destination = base / f"{version}-{host}"
    if binaries(version):
        try:
            verify(destination / "bin", version)
            return
        except (OSError, ValueError, subprocess.TimeoutExpired):
            pass
    partial = base / f".{version}-{host}.partial"
    if partial.exists() or partial.is_symlink():
        info = partial.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid():
            raise ValueError("ADM's pending Node installation directory is invalid.")
        shutil.rmtree(partial)
    partial.mkdir(mode=0o700)
    try:
        stem = f"node-v{version}-{host}"
        archive = partial / "node.tar.gz"
        download(f"https://nodejs.org/dist/v{version}/{stem}.tar.gz", archive, expected)
        staged = extract(archive, partial, stem)
        verify(staged / "bin", version)
        previous = partial / "previous"
        if destination.exists() or destination.is_symlink():
            destination.rename(previous)
        try:
            staged.rename(destination)
        except OSError:
            if previous.exists() or previous.is_symlink():
                previous.rename(destination)
            raise
    finally:
        shutil.rmtree(partial)


if __name__ == "__main__":
    os.umask(0o077)
    try:
        install(sys.argv[1])
    except (OSError, tarfile.TarError, subprocess.TimeoutExpired, ValueError) as error:
        print(str(error) if type(error) is ValueError else "Node installation did not finish. Retry from Toolchain.", file=sys.stderr)
        sys.exit(1)
