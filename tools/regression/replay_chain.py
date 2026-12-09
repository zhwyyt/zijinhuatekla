"""Replay the full T3 chain on frozen batches and diff two replays file by file.

run:  copy the frozen inputs of each batch, then run offline.py all, attachments,
      part roles/support brackets and corbels with the current code.
diff: compare every produced file of two runs; JSON by parsed value, logs skipped,
      each run's own root path normalised.
"""
import argparse
import gzip
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO/"src"))
from zijinhua_tekla.t3 import layout
INPUTS = ("batch", "selection", "host-types.json", "member-prefixes.json")


def stage(root, log, *args):
    env = dict(os.environ, PYTHONPATH=str(REPO/"src"),
               PYTHONUTF8="1", OPENBLAS_NUM_THREADS="1", OMP_NUM_THREADS="1",
               # Fixed by default so two replays are byte-comparable; set PYTHONHASHSEED to vary it.
               PYTHONHASHSEED=os.environ.get("PYTHONHASHSEED", "0"))
    with (root/f"{log}.log").open("w", encoding="utf8") as f:
        code = subprocess.run([sys.executable, "-u", *map(str, args)], stdout=f, stderr=subprocess.STDOUT,
                              cwd=REPO, env=env).returncode
    print(root.name, log, code, flush=True)
    if code:
        raise SystemExit(f"{root.name} {log} failed, see {root/(log+'.log')}")


def replay(source, root):
    if root.exists():
        raise SystemExit(f"{root} already exists")
    root.mkdir(parents=True)
    for name in INPUTS:
        path = source/name
        if path.is_dir():
            shutil.copytree(path, root/name)
        elif path.is_file():
            shutil.copy2(path, root/name)
    stage(root, "offline", REPO/"tools/batch/offline.py", root, "all")
    geo = root/layout.GEOMETRY
    relations = root/layout.RELATIONS
    # Attachments read the accepted slice that offline.py stores gzipped beside each ledger.
    (root/layout.SECTIONS).mkdir()
    for packed in sorted(root.glob("evidence/*/slice.json.gz")):
        (root/layout.SECTIONS/(packed.parent.name+".json")).write_bytes(gzip.decompress(packed.read_bytes()))
    stage(root, "attachments", REPO/"tools/run_attachment_units.py", root/"batch", geo, root/layout.SECTIONS,
          root/layout.LEDGERS, root/"attachments", "--relations", relations)
    if (root/"host-types.json").is_file():
        cli = ("-m", "zijinhua_tekla.cli")
        stage(root, "roles", *cli, "recognize-part-roles", "--batch", root/"batch", "--geometry", geo,
              "--sections", root/layout.SECTIONS, "--ledgers", root/layout.LEDGERS, "--attachments", root/"attachments",
              "--host-types", root/"host-types.json", "--relations", relations, "--out", root/"roles")
        stage(root, "corbels", *cli, "recognize-corbels", "--geometry", geo, "--attachments", root/"attachments",
              "--host-types", root/"host-types.json", "--out", root/"corbels")


def load(path, root, ignore_digests=False):
    text = path.read_text("utf8", errors="replace")
    for spelling in {str(root), root.as_posix(), str(root).replace("\\", "\\\\")}:
        text = text.replace(spelling, "<ROOT>")
    if path.suffix == ".json":
        try:
            return strip_implementation(json.loads(text), ignore_digests)
        except ValueError:
            pass
    return text


def strip_implementation(value, ignore_digests=False):
    """Source-file digests change with any refactor; they record provenance, not results.
    With ignore_digests every *Sha256 field is dropped, for changes that only re-encode files."""
    suffix = "sha256" if ignore_digests else "implementationsha256"
    if isinstance(value, dict):
        return {k: strip_implementation(v, ignore_digests) for k, v in value.items() if not k.lower().endswith(suffix)}
    if isinstance(value, list):
        return [strip_implementation(v, ignore_digests) for v in value]
    return value


def diff(left, right, ignore_digests=False):
    def files(root):
        return {p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file() and p.suffix != ".log"}
    a, b = files(left), files(right)
    problems = [f"only in {left}: {p}" for p in sorted(a-b)] + [f"only in {right}: {p}" for p in sorted(b-a)]
    same = 0
    for rel in sorted(a & b):
        if (left/rel).read_bytes() == (right/rel).read_bytes() or load(left/rel, left, ignore_digests) == load(right/rel, right, ignore_digests):
            same += 1
        else:
            problems.append(f"differs: {rel}")
    print(f"{same} identical files, {len(problems)} problems")
    for line in problems:
        print(" ", line)
    return problems


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    run_parser = sub.add_parser("run")
    run_parser.add_argument("out", type=Path)
    run_parser.add_argument("sources", type=Path, nargs="+")
    diff_parser = sub.add_parser("diff")
    diff_parser.add_argument("left", type=Path)
    diff_parser.add_argument("right", type=Path)
    diff_parser.add_argument("--ignore-digests", action="store_true",
                             help="drop every *Sha256 field before comparing JSON values")
    args = parser.parse_args()
    if args.command == "run":
        for source in args.sources:
            replay(source.resolve(), args.out.resolve()/source.name)
    else:
        problems = [p for name in sorted({d.name for d in args.left.iterdir() if d.is_dir()})
                    for p in diff(args.left/name, args.right/name, args.ignore_digests)]
        sys.exit(int(bool(problems)))
