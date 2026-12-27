"""Run the worker or a job's supervisor as usual, but blind to other builds and the free space of this Mac: those would keep a fixture's build waiting."""
import pathlib
import runpy
import sys
import types

worker = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(worker))
import adm_resources

adm_resources.processes = lambda: ""
adm_resources.shutil = types.SimpleNamespace(disk_usage=lambda path: types.SimpleNamespace(total=500 << 30, used=0, free=200 << 30))
runpy.run_path(str(worker / ("adm_host.py" if sys.argv[1] == "job" else "adm_worker.py")), run_name="__main__")
