import argparse
from pathlib import Path

from .pipeline.offline import run_model_recognition, run_offline_analysis
from .reports.offline import write_offline_analysis_report
from .reports.recognition import write_recognition_workbook
from .reports.combined import export_combined_excel


def analyze(root, truth_root, member_id, assembly_id=None):
    result = run_offline_analysis(root, truth_root, member_id, assembly_id)
    return result.member, result.assembly, result.aligned_rows


def build_parser():
    parser = argparse.ArgumentParser(description="Zijinhua Tekla model recognition.")
    sub = parser.add_subparsers(dest="command", required=True)

    emit_parser = sub.add_parser("emit-excel", help="Model -> recognition Excel. No factory workbook.")
    _add_model_args(emit_parser)

    compare_parser = sub.add_parser("compare", help="Recognition vs factory workbook. Does not change labels.")
    _add_model_args(compare_parser)
    compare_parser.add_argument("--truth-root", required=True)

    analyze_parser = sub.add_parser("analyze", help="Emit plus optional compare. Default does not write DXF.")
    _add_model_args(analyze_parser)
    analyze_parser.add_argument("--truth-root", default="")
    analyze_parser.add_argument("--draw", action="store_true", help="Also write BOX drawing steps DXF.")
    sub.add_parser("gui", help="Open the combined Tekla export Excel GUI.")
    corbel_parser = sub.add_parser("recognize-corbels", help="Recognize outward corbel units from staged Tekla evidence.")
    corbel_parser.add_argument("--sections", type=Path, help="Body-axis evidence for older attachment snapshots")
    corbel_parser.add_argument("--geometry", type=Path, required=True)
    corbel_parser.add_argument("--attachments", type=Path, required=True)
    corbel_parser.add_argument("--host-types", type=Path, required=True)
    corbel_parser.add_argument("--out", type=Path, required=True)
    rel_parser = sub.add_parser("part-relations", help="Measure finite relationships within and between assemblies.")
    for flag in ("batch","geometry","out"):
        rel_parser.add_argument("--"+flag,type=Path,required=True)
    rel_parser.add_argument("--lifting-template", type=Path, help="Project-approved lifting lug geometry")
    roles_parser = sub.add_parser("recognize-part-roles", help="Recognize staged assembly part roles and list site splice plates.")
    for flag in ("batch","geometry","sections","ledgers","attachments","host-types","out"):
        roles_parser.add_argument("--"+flag, type=Path, required=True)
    roles_parser.add_argument("--lifting-template", type=Path, help="Project-approved lifting lug geometry")
    roles_parser.add_argument("--joint-context", type=Path, help="Cross-check adjacent joint members already included in the geometry snapshot")
    roles_parser.add_argument("--relations", type=Path, required=True, help="Same-batch L3 part-relations facts")
    review_parser = sub.add_parser("part-role-review", help="Generate the offline 3D part-role review page.")
    material_parser = sub.add_parser("main-material-review", help="Review assembly main materials in 3D.")
    material_parser.add_argument("--batch", type=Path, help="Matching R1 snapshot for bolt axes and stud groups")
    for flag in ("ledgers", "geometry", "out"):
        material_parser.add_argument("--" + flag, type=Path, required=True)
    for flag in ("roles", "geometry", "out"):
        review_parser.add_argument("--" + flag, type=Path, required=True)
    batch_parser = sub.add_parser("export-excel", help="Export member roles, complexity and part features for a bundle.")
    batch_parser.add_argument("--root", required=True)
    batch_parser.add_argument("--project-name", required=True)
    batch_parser.add_argument("--project-area", required=True)
    batch_parser.add_argument("--out", default="outputs")
    return parser


def _add_model_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--root", required=True)
    parser.add_argument("--member-id", required=True)
    parser.add_argument("--assembly-id", default="")
    parser.add_argument("--out", default="outputs")


def main(argv=None):
    args = build_parser().parse_args(argv)

    if args.command == "main-material-review":
        from .reports.main_material_review import export_main_material_review

        count = export_main_material_review(args.ledgers, args.geometry, args.out, args.batch)
        print(f"Parts={count} Output={args.out}")
        return

    if args.command == "part-role-review":
        from .reports.part_role_review import export_role_review

        count = export_role_review(args.roles, args.geometry, args.out)
        print(f"Parts={count} Output={args.out}")
        return

    if args.command == "part-relations":
        from .geometry_facts.part_relations import export_relations
        result = export_relations(args.batch,args.geometry,args.out,args.lifting_template)
        print(f"Relations={len(result['relations'])} Output={args.out}")
        return

    if args.command == "recognize-part-roles":
        from .reports.assembly_part_roles import export_part_roles

        result = export_part_roles(args.batch, args.geometry, args.sections, args.ledgers,
                                   args.attachments, args.host_types, args.lifting_template, args.out,
                                   args.relations, args.joint_context)
        from .reports.support_brackets import export_support_brackets
        brackets = export_support_brackets(args.geometry, args.attachments, args.out/"零件角色.json",
                                          args.host_types, args.out)
        print(f"Parts={len(result['parts'])} Review={result['counts'].get('待核',0)} "
              f"SupportBrackets={len(brackets['groups'])} Output={args.out}")
        return

    if args.command == "recognize-corbels":
        from .reports.profile_corbels import export_profile_corbels

        result = export_profile_corbels(args.geometry, args.attachments, args.host_types, args.out, args.sections)
        print(f"Corbels={result['unitCount']} Parts={result['uniquePartCount']} Output={args.out}")
        return

    if args.command == "gui":
        from .gui.report_gui import main as run_gui

        run_gui()
        return

    root = Path(args.root)
    out_dir = Path(args.out)
    if args.command == "export-excel":
        result = export_combined_excel(root, args.project_name, args.project_area, out_dir)
        print(f"Wrote {result.path}")
        print(f"Roles={result.role_row_count} Complexity={result.complexity_row_count} Parts={result.feature_row_count} Errors={result.error_count}")
        print(f"AxisReview={result.axis_review_count} ConnectionReview={result.connection_review_count}")
        if result.error_count:
            raise SystemExit(1)
        return
    assembly_id = args.assembly_id or None
    include_drawings = bool(getattr(args, "draw", False))

    if args.command == "emit-excel":
        result = run_model_recognition(root, args.member_id, assembly_id, include_drawings=False)
        paths = write_recognition_workbook(result, out_dir, args.member_id)
        print(f"Wrote {paths.xlsx_path}")
        print(f"Wrote {paths.json_path}")
        return

    truth_root = Path(args.truth_root) if getattr(args, "truth_root", "") else None
    result = run_offline_analysis(
        root,
        truth_root,
        args.member_id,
        assembly_id,
        include_drawings=include_drawings,
    )
    recognition_paths = write_recognition_workbook(result, out_dir, args.member_id)
    print(f"Wrote {recognition_paths.xlsx_path}")
    print(f"Wrote {recognition_paths.json_path}")
    if truth_root is None:
        return
    paths = write_offline_analysis_report(result, out_dir, args.member_id, include_drawings=include_drawings)
    print(f"Wrote {paths.csv_path}")
    print(f"Wrote {paths.json_path}")
    print(f"Wrote {paths.spatial_csv_path}")
    print(f"Wrote {paths.spatial_json_path}")
    print(f"Wrote {paths.quality_csv_path}")
    print(f"Wrote {paths.quality_json_path}")
    print(f"Wrote {paths.quality_review_tasks_path}")
    print(f"Wrote {paths.quality_review_tasks_csv_path}")
    print(f"Wrote {paths.quality_review_summary_path}")
    print(f"Wrote {paths.quality_review_summary_csv_path}")
    print(f"Wrote {paths.missing_candidates_path}")
    print(f"Wrote {paths.missing_candidates_csv_path}")
    print(f"Wrote {paths.conflict_candidates_path}")
    print(f"Wrote {paths.conflict_candidates_csv_path}")
    print(f"Wrote {paths.manufacturing_scope_path}")
    print(f"Wrote {paths.manufacturing_scope_csv_path}")
    print(f"Wrote {paths.box_main_material_segments_path}")
    print(f"Wrote {paths.box_main_material_segments_csv_path}")
    print(f"Wrote {paths.box_part_spatial_relations_path}")
    print(f"Wrote {paths.box_part_spatial_relations_csv_path}")
    if include_drawings:
        print(f"Wrote {paths.box_assembly_drawing_steps_path}")
        print(f"Wrote {paths.box_assembly_drawing_steps_csv_path}")
        print(f"Wrote {paths.box_assembly_drawing_steps_md_path}")
        print(f"Wrote {paths.box_assembly_drawing_steps_dxf_path}")
    print(f"Wrote {paths.box_station_topology_diagnostics_path}")
    print(f"Wrote {paths.box_station_topology_diagnostics_csv_path}")
    print(f"Wrote {paths.markdown_path}")


if __name__ == "__main__":
    main()
