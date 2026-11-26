from concurrent.futures import ProcessPoolExecutor
from hashlib import sha256
import json
import os
from pathlib import Path
import sys
import time

from run_native_model_representation_audit import summarize_part

root = Path(sys.argv[1]).resolve()
cache = root/"native-cache"

def calculate(path):
    raw = path.read_bytes()
    try:
        part = json.loads(raw)
    except ValueError:
        return None
    if part["scopeRole"] == "TARGET":
        result = summarize_part(part,sha256(raw).hexdigest())
        (cache/path.name).write_text(json.dumps(result, ensure_ascii=False, allow_nan=False),encoding="utf8")
    return path.name

if __name__ == "__main__":
    cache.mkdir(exist_ok=True)
    done = {p.name for p in cache.glob("*.json")}
    with ProcessPoolExecutor(4) as executor:
        while True:
            files = list((root/"batch/parts").glob("*.json"))
            todo = [p for p in files if p.name not in done and time.time()-p.stat().st_mtime>2]
            if todo:
                for name in executor.map(calculate,todo,chunksize=5):
                    if name:
                        done.add(name)
            elif (root/"batch/manifest.json").is_file():
                break
            else:
                time.sleep(4)
