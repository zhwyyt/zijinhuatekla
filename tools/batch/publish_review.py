"""Batch stages `features` (L4) and the older `publish`. Implementation: zijinhua_tekla.t3."""
import argparse
from pathlib import Path

from zijinhua_tekla.t3 import layout
from zijinhua_tekla.t3.l4_features import collect_features
from zijinhua_tekla.t3.publish import publish


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("root", type=Path)
    parser.add_argument("stage", choices=("features", "publish"))
    args = parser.parse_args()
    geometry_file = args.root / layout.GEOMETRY
    cache = args.root / layout.FEATURES
    (collect_features if args.stage == "features" else publish)(args.root, geometry_file, cache)
