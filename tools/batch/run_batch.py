"""Batch stages: `geometry` (L2 facts, directions, groups) or `material` (L7 per-assembly)."""
import argparse
from pathlib import Path

from zijinhua_tekla.t3.l2_geometry import geometry_stage


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("root", type=Path)
    parser.add_argument("stage", choices=("geometry", "material"))
    parser.add_argument("--offset", type=int, default=0)
    parser.add_argument("--stride", type=int, default=1)
    args = parser.parse_args()
    if args.stage == "geometry":
        geometry_stage(args.root)
    else:
        from zijinhua_tekla.t3.l7_assemblies import run
        run(args.root, args.root, args.stride, args.offset, None)
