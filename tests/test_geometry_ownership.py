import unittest

from tools.check_geometry_ownership import strict_errors, violations
from zijinhua_tekla.classifiers.review_features import part_features
from zijinhua_tekla.interpretation.edge_connection import opposite_edge_connection


class GeometryOwnershipTests(unittest.TestCase):
    def test_production_interpreters_obey_boundary(self):
        self.assertEqual(violations(), [])

    def test_imports_raw_faces_and_matrix_math_cannot_enter_interpretation(self):
        for line in ("from shapely.geometry import Polygon", "from numpy import dot",
                     "from ..classifiers import plate_joint_roles", "area = a @ b",
                     "faces = obj.get('finalFaces')", "gap = hit['signedOffsetsMm'][0]\nif gap < 0: pass",
                     "half = item['widthMm'] / 2"):
            with self.subTest(line=line):
                self.assertTrue(strict_errors(line))

    def test_end_position_uses_coplanar_tolerance_and_only_published_facts(self):
        import numpy as np
        from test_staged_part_roles import slab
        from zijinhua_tekla.geometry_facts.material_boundary import end_position, plate_data
        from zijinhua_tekla.interpretation.terminal_plate import terminal_hosts

        part = slab(-10,10,-10,10,0,4)
        raw = part.pop("finalFaces")
        contacts = [("host", "bottom", "end", {})]
        for offset, accepted in ((-1e-6,True), (0,True), (1e-6,True), (.8,True), (1,True), (1.01,False)):
            with self.subTest(offset=offset):
                fact = end_position(part, {"host":np.array([[0,0,-50], [0,0,offset]])}, [0,0,1])
                self.assertEqual(bool(terminal_hosts(fact, contacts, "H")), accepted)
        self.assertIsNotNone(plate_data(part))
        part["finalFaces"] = raw
        del part["localGeometry"]["regions"][0]["broadSurfaces"]
        self.assertIsNone(plate_data(part))
        del part["localGeometry"]["facePlanes"]
        missing = end_position(part, {"host":np.array([[0,0,0]])}, [0,0,1])
        self.assertEqual(missing["status"], "UNAVAILABLE")
        self.assertFalse(terminal_hosts(missing,contacts,"H"))

    def test_section_shell_is_consumed_without_raw_faces_and_cannot_be_recovered(self):
        from test_staged_part_roles import slab
        from zijinhua_tekla.geometry_facts.planar_shell import assembly_shell, section_shell_facts
        from zijinhua_tekla.geometry_facts.sections import slice_part

        p = dict(slab(0,10,0,8,0,4), id="p", part="p", sourceSha256="digest")
        p["sectionShell"] = section_shell_facts(p)
        original = p.pop("finalFaces")
        def restore():
            return assembly_shell(["p"], {"p":p}, {"batchId":"batch"}, {"parts/p.json":"digest"})
        shell, = restore()["parts"]
        cut = slice_part(shell,[0,0,0],[1,0,0],5)
        self.assertEqual(cut["state"], "SECTION_READY")
        self.assertAlmostEqual(cut["geometry"].area, 32.)
        p["finalFaces"] = original
        del p["sectionShell"]
        with self.assertRaisesRegex(ValueError, "p 缺少切片用有限面"):
            restore()

    def test_failed_shell_blocks_only_stations_in_its_verified_extent(self):
        import numpy as np
        from test_staged_part_roles import slab
        from zijinhua_tekla.geometry_facts.planar_shell import assembly_shell, section_shell_facts
        from zijinhua_tekla.geometry_facts.sections import sample, stable_sections

        host = dict(slab(0,400,0,10,0,4), part="h", sourceSha256="h")
        host["sectionShell"] = section_shell_facts(host)
        failed = dict(slab(149.999,150.001,0,10,0,4), part="p", sourceSha256="p",
                      sectionShell={"state":"UNRESOLVED", "reason":"开壳"})
        parts = {"h":host, "p":failed}
        def run():
            assembly = assembly_shell(list(parts), parts, {"batchId":"batch"},
                                      {f"parts/{pid}.json":pid for pid in parts})
            return sample(assembly, np.zeros(3), np.array([1.,0.,0.]), {75.,275.})
        scan = run()
        for frame in scan["frames"]:
            inside = 149.999 <= frame["requestedMm"] <= 150.001
            self.assertEqual(frame["issues"], {"p":"开壳"} if inside else {})
            self.assertNotIn("p",frame["sections"])
        self.assertTrue(any(f["issues"] for f in scan["frames"]))
        stable = stable_sections("h", {"native":{"pathStart":[0,0,0],"pathEnd":[400,0,0]}}, scan)
        self.assertTrue(stable)
        self.assertTrue(all(not scan["frames"][i]["issues"] for i in stable))
        del failed["localGeometry"]["boundsGlobalMm"]
        self.assertTrue(all(f["issues"]=={"p":"开壳"} for f in run()["frames"]))

    def test_old_geometry_cannot_replace_missing_hole_measurements(self):
        facts = dict(family="平板", openIssues=[], finalFaces=[{"vertices":[0,1,2]}],
                     openings=[], boltGroups=[], geometryFeatures=dict(form="平板",shape="方块",
                     faceIds=[],thicknessCuts=dict(faces=[],unresolved=[])))
        self.assertIn("缺少孔位",part_features(facts)["holes"])
        self.assertEqual(part_features(facts)["bevel"],"无剖口")
        self.assertIsNone(opposite_edge_connection("p",{"finalFaces":facts["finalFaces"]},{}))
