import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

# 用法: offline.py <批次目录> <geom|interfaces|axes|body|publish> [接口验证工具目录]
here = Path(__file__).resolve().parent
repo = here.parents[1]
core = repo / "tools"
root = Path(sys.argv[1]).resolve()
mode = sys.argv[2]
validation = Path(sys.argv[3]).resolve() if len(sys.argv) > 3 else None
os.environ.update(PYTHONPATH=os.pathsep.join(map(str,(repo/"src",core,here))), PYTHONUTF8="1", OPENBLAS_NUM_THREADS="1", OMP_NUM_THREADS="1")

def stage(log, *args):
    with (root/(log+".log")).open("w",encoding="utf8") as f:
        result=subprocess.run([sys.executable,"-u",*map(str,args)],stdout=f,stderr=subprocess.STDOUT,cwd=repo)
    print(log,result.returncode,flush=True)
    result.check_returncode()

geo = root/"geometry/实例几何证据.json"
directions = root/"directions/方向候选与实际跨度.json"
groups = root/"groups/构件方向分组.json"
supplement = root/"weld-context/weld-context.json"
if mode == "geom":
    stage("geometry",here/"run_batch.py",root,"geometry")
    stage("features",here/"publish_review.py",root,"features")
elif mode == "interfaces":
    if validation is None:
        sys.exit("interfaces 阶段需要传入接口验证工具目录")
    stage("weld-validation",validation/"validate_weld_context.py",root/"batch","--supplement",supplement,"--out",root/"weld-validation")
    stage("interfaces",validation/"validate_interfaces.py",root/"batch","--supplement",supplement,"--prior",root/"weld-validation/welds.json","--out",root/"interfaces")
elif mode == "axes":
    stage("axes",core/"run_spatial_axis_trial.py",root/"batch",root/"interfaces",geo,directions,groups,root/"candidates.json")
elif mode == "body":
    with ThreadPoolExecutor(max_workers=5) as pool:
        tasks = [pool.submit(stage,f"body-{i}",core/"run_frozen_main_material.py",root,root,"--stride",5,"--offset",i) for i in range(5)]
        for t in tasks:
            t.result()
elif mode == "publish":
    stage("publish",here/"publish_current.py",root)
