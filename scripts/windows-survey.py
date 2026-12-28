"""Run every worker test file on Windows, eight at a time, and say which ones pass. Many use stand-in programs written for a Mac, so a failure here is a list to read, not a verdict."""
import concurrent.futures
import contextlib
import os
import pathlib
import re
import subprocess
import sys
import tempfile

WORKER = pathlib.Path(__file__).resolve().parents[1] / "worker"
out = pathlib.Path(sys.argv[1])
out.mkdir(parents=True, exist_ok=True)


# A program that still runs after 45 seconds writes down where it is.
stacks = out / "stacks"
stacks.mkdir(exist_ok=True)
(stacks / "sitecustomize.py").write_text(f"import faulthandler,os,sys\nfaulthandler.dump_traceback_later(45, file=open(os.path.join({str(stacks.resolve())!r}, f'{{os.getpid()}}.txt'), 'w'))\n")


def run(name):
    env = {**os.environ, "PYTHONPATH": os.pathsep.join([str(stacks.resolve()), str(WORKER / "tests"), str(WORKER)]), "ADM_DATA_DIR": tempfile.mkdtemp(), "ADM_NATIVE_TERMINAL": "off"}
    try:
        done = subprocess.run([sys.executable, "-W", "ignore", "-m", "pytest", "-q", "-p", "no:cacheprovider", "--timeout=60", str(WORKER / f"tests/{name}.py")],
                              env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True, errors="replace", timeout=420)
        text = done.stdout + done.stderr
    except subprocess.TimeoutExpired as error:
        text = (error.stdout or b"").decode(errors="replace") + "\nTOO LONG"
    (out / f"{name}.log").write_text(text, encoding="utf-8")
    return name, (re.findall(r"(?m)^=*\s*(.*(?:passed|failed|error|skipped).* in .*?)=*$", text) or text.strip().splitlines()[-1:] or ["nothing"])[-1]


names = sorted(path.stem for path in (WORKER / "tests").glob("test_*.py") if path.stem != "test_windows")  # It has its own job.
with concurrent.futures.ThreadPoolExecutor(8) as pool:
    for name, said in pool.map(run, names):
        print(f"{name:34} {said}", flush=True)
for path in stacks.glob("*.txt"):
    with contextlib.suppress(OSError):
        if not path.stat().st_size:
            path.unlink()
