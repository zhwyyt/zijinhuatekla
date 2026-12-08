"""Audit geometric operations in the T3 consumers and enforce the migrated boundary."""
import argparse
import ast
import re
from hashlib import sha256
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT / "src/zijinhua_tekla"
BASELINE = ROOT / "cases/t3-geometry-ownership.json"
# Entrypoints that still mix orchestration, role assignment and geometric evidence.
LEGACY = (
    "classifiers/plate_joint_roles.py", "classifiers/profile_corbel_roles.py",
    "classifiers/section_plate_roles.py", "classifiers/section_main_material.py",
    "classifiers/profile_body_sections.py", "classifiers/attachment_regions.py",
    "classifiers/splice_plates.py", "classifiers/body_membership.py",
    "classifiers/direction_groups.py", "classifiers/instance_directions.py",
    "classifiers/local_direction_groups.py", "classifiers/spatial_axis_candidates.py",
    "classifiers/review_features.py", "classifiers/part_relations.py", "reports/assembly_part_roles.py",
    "reports/profile_corbels.py",
)
RUNNERS = ("run_section_main_material.py", "run_frozen_main_material.py",
           "run_attachment_units.py", "run_spatial_axis_trial.py", "run_candidate_sections.py", "batch/run_batch.py")
RAW = {"finalFaces", "vertices", "finalSolid", "rawSolid", "rawFaces", "operativeSolid"}
OPS = {"dot", "cross", "norm", "distance", "buffer", "difference", "covers", "intersection",
       "minimum_rotated_rectangle", "hausdorff_distance", "unary_union", "area", "length",
       "convex_hull", "boundary", "Polygon", "LineString", "Point", "project", "ptp",
       "face_cache", "basis", "slice_part", "segment_region"}
PURE_IMPORTS = {"collections", "__future__", "typing", "hole_labels", "contracts.hole_labels"}


def geometry_op(node):
    if isinstance(node, ast.Constant) and isinstance(node.value,str) and node.value in RAW:
        return node.value
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.MatMult):
        return "@"
    if isinstance(node, ast.Attribute) and node.attr in OPS:
        return node.attr
    if isinstance(node, ast.Call) and isinstance(node.func,ast.Name) and node.func.id in OPS:
        return node.func.id


def strict_errors(source):
    errors = []
    tree = ast.parse(source)
    # Follow aliases of published measurements to catch a second decision on their sign.
    numeric = set()
    def measurement(expr):
        return any((isinstance(n, ast.Constant) and isinstance(n.value, str)
                    and re.search(r"(?:Mm2?|Deg)$", n.value))
                   or isinstance(n, ast.Name) and n.id in numeric for n in ast.walk(expr))
    assignments = [n for n in ast.walk(tree) if isinstance(n, ast.Assign)]
    while True:
        prior = len(numeric)
        for assignment in assignments:
            if measurement(assignment.value):
                numeric.update(n.id for t in assignment.targets for n in ast.walk(t)
                               if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store))
        if len(numeric) == prior:
            break
    for node in ast.walk(tree):
        if isinstance(node, ast.Compare) and any(isinstance(op, (ast.Lt, ast.LtE, ast.Gt, ast.GtE)) for op in node.ops):
            if measurement(node):
                errors.append((node.lineno, "解释层按实测值重新判定"))
        if isinstance(node, ast.BinOp) and measurement(node):
            errors.append((node.lineno, "解释层对已发布测量值重新运算"))
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in ("__import__", "eval", "exec"):
            errors.append((node.lineno, "解释层动态执行或导入"))
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            names = ([node.module or ""] if isinstance(node,ast.ImportFrom) else [n.name for n in node.names])
            for name in names:
                if name not in PURE_IMPORTS:
                    errors.append((node.lineno, "解释层依赖 "+name))
        op = geometry_op(node)
        if op:
            errors.append((node.lineno, "几何运算或原始实体 "+op))
    return errors


def local_dependencies(path, tree):
    """Resolve project-local imports without importing or executing project code."""
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            roots = [path.parents[node.level-1]] if node.level else [ROOT/"src", ROOT/"tools", ROOT]
            module = (node.module or "").split(".") if node.module else []
            names = [module] + [module + [alias.name] for alias in node.names]
        elif isinstance(node, ast.Import):
            roots = [ROOT/"src", ROOT/"tools", ROOT]
            names = [alias.name.split(".") for alias in node.names]
        else:
            continue
        for root in roots:
            for name in names:
                if not name or "*" in name:
                    continue
                file = root.joinpath(*name).with_suffix(".py")
                if file.is_file():
                    yield file


def consumer_sources():
    pending = [PACKAGE/name for name in LEGACY] + [ROOT/"tools"/name for name in RUNNERS]
    seen = set()
    while pending:
        path = pending.pop()
        if path in seen or (PACKAGE/"geometry_facts") in path.parents:
            continue
        seen.add(path)
        tree = ast.parse(path.read_text("utf8"))
        yield path, tree
        pending.extend(local_dependencies(path, tree))


def inventory():
    result = {}
    for path, tree in consumer_sources():
        prefix = path.relative_to(ROOT).as_posix()+"#"

        def record(name, node):
            operations = sorted({op for child in ast.walk(node) if (op := geometry_op(child))})
            if operations:
                result[prefix+name] = dict(digest=sha256(ast.dump(node).encode()).hexdigest(),
                                           operations=operations)

        def inspect(body, scope=""):
            outside = []
            for node in body:
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    record(scope+node.name, node)
                elif isinstance(node, ast.ClassDef):
                    inspect(node.body, scope+node.name+".")
                else:
                    outside.append(node)
            record(scope+"<module>", ast.Module(body=outside, type_ignores=[]))
        inspect(tree.body)
    return result


def violations():
    errors = []
    for path in (PACKAGE/"interpretation").rglob("*.py"):
        for line,reason in strict_errors(path.read_text("utf8")):
            errors.append(f"{path.relative_to(ROOT)}:{line} {reason}")
    # A fact producer can share value contracts, never call an interpreter or role engine.
    for path in (PACKAGE/"geometry_facts").rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text("utf8"))):
            names = []
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                names = [(node.module or "") + "." + alias.name for alias in node.names]
            for name in names:
                if set(name.split(".")) & {"interpretation","reports","classifiers"}:
                    errors.append(f"{path.name}:{node.lineno} 事实生产者反向依赖 {name}")
    before = json.loads(BASELINE.read_bytes())
    current = inventory()
    for key,value in current.items():
        if before.get(key) != value:
            errors.append(key+" 新增或改动的几何计算必须迁移至事实模块")
    for key in sorted(before.keys() - current.keys()):
        errors.append(key+" 已移除的计算须同时从存量清单删除")
    return errors


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--list",action="store_true",help="列出当前尚含几何操作的函数")
    parser.add_argument("--require-complete", action="store_true", help="仍有几何操作登记项时退出失败，用于全链验收")
    args = parser.parse_args()
    if args.list:
        for key,value in sorted(inventory().items()):
            print(key, ", ".join(value["operations"]))
    errors = violations()
    for message in errors:
        print(message)
    print(f"仍登记几何操作的函数 {len(inventory())}，边界检查问题 {len(errors)}")
    raise SystemExit(bool(errors) or (args.require_complete and bool(inventory())))
