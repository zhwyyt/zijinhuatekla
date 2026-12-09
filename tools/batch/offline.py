import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

# 用法: offline.py <批次目录> <all|geom|interfaces|axes|body|publish>
here = Path(__file__).resolve().parent
repo = here.parents[1]
core = repo / "tools"
root = Path(sys.argv[1]).resolve()
mode = sys.argv[2]
os.environ.update(PYTHONPATH=str(repo/"src"), PYTHONUTF8="1", OPENBLAS_NUM_THREADS="1", OMP_NUM_THREADS="1")
sys.path.insert(0, str(repo/"src"))
from zijinhua_tekla.t3 import layout

def stage(log, *args):
    with (root/(log+".log")).open("w",encoding="utf8") as f:
        result=subprocess.run([sys.executable,"-u",*map(str,args)],stdout=f,stderr=subprocess.STDOUT,cwd=repo)
    print(log,result.returncode,flush=True)
    result.check_returncode()

geo = root/layout.GEOMETRY
directions = root/layout.DIRECTIONS
groups = root/layout.GROUPS
stages = ("geom", "interfaces", "axes", "body", "publish")
if mode not in (*stages, "all"):
    raise SystemExit(f"未知阶段 {mode}，可用 all 或 {', '.join(stages)}")
for step in stages if mode == "all" else (mode,):
    if step == "geom":
        stage("geometry",here/"run_batch.py",root,"geometry")
        stage("features",here/"publish_review.py",root,"features")
    elif step == "interfaces":
        (root/"interfaces").mkdir(exist_ok=True)
        stage("interfaces","-m","zijinhua_tekla.cli","part-relations","--batch",root/"batch",
              "--geometry",geo,"--out",root/layout.RELATIONS)
    elif step == "axes":
        stage("axes",core/"run_spatial_axis_trial.py",root/"batch",root/"interfaces",geo,directions,groups,root/layout.CANDIDATES)
    elif step == "body":
        with ThreadPoolExecutor(max_workers=5) as pool:
            tasks = [pool.submit(stage,f"body-{i}",core/"run_frozen_main_material.py",root,root,"--stride",5,"--offset",i) for i in range(5)]
            for t in tasks:
                t.result()
    elif step == "publish":
        stage("publish",here/"publish_current.py",root)
