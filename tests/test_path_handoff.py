import unittest
from copy import deepcopy

from test_recognition_contracts import folded_plate_without_confirmed_faces
from zijinhua_tekla.geometry_facts.directions import group_instance_candidates
from zijinhua_tekla.geometry_facts.instance_geometry_facts import local_geometry
from tools.run_spatial_axis_trial import verify_path_handoff


class PathHandoffTests(unittest.TestCase):
    def test_each_measured_segment_has_the_candidates_of_its_own_region(self):
        part = folded_plate_without_confirmed_faces()
        facts = local_geometry(part)
        assembly = group_instance_candidates([part], [facts])
        lookup = {part["id"]: part}
        self.assertEqual(verify_path_handoff(assembly, lookup), [])
        paths = assembly["parts"][0]["pathSegments"]
        self.assertEqual([p["candidateIds"] for p in paths],
                         [["fold/1/1", "fold/1/2"], ["fold/2/1", "fold/2/2"]])
        for corruption in ("missing", "wrong candidate", "wrong segment", "no reason"):
            with self.subTest(corruption=corruption):
                broken = deepcopy(assembly)
                records = broken["parts"][0]["pathSegments"]
                if corruption == "missing":
                    records.pop()
                elif corruption == "wrong candidate":
                    records[0]["candidateIds"] = ["unknown"]
                elif corruption == "wrong segment":
                    records[0]["candidateIds"] = records[1]["candidateIds"]
                else:
                    records[0].update(candidateIds=[], reason="")
                with self.assertRaises(ValueError):
                    verify_path_handoff(broken, lookup)

    def test_curved_profile_keeps_its_straight_leg_and_the_arc_reason(self):
        part = folded_plate_without_confirmed_faces()
        part.update(family="带弧段型材路径")
        part["native"].update(profile="BH", contourPoints=[
            [-20,0,20], [-10,0,5], [0,0,0], [100,0,0]])
        part["segments"] = [
            dict(kind="三点圆弧", controls=[0,1,2]),
            dict(part["segments"][0], controls=[2,3])]
        facts = local_geometry(part)
        self.assertEqual([c["kind"] for c in facts["curves"]], ["三点圆弧"])
        assembly = group_instance_candidates([part], [facts])
        issues = verify_path_handoff(assembly, {"fold":part})
        self.assertEqual([(p["segmentIndex"],p["kind"]) for p in issues], [(1,"三点圆弧")])
        self.assertEqual(assembly["parts"][0]["pathSegments"][1]["candidateIds"], ["fold/2/1"])
        part.update(family="弧形板带")
        part["frame"].update(axisX=[1,0,0], axisY=[0,0,1])
        part["native"]["profile"] = "PL2*20"
        facts = local_geometry(part)
        assembly = group_instance_candidates([part], [facts])
        self.assertEqual([p["segmentIndex"] for p in verify_path_handoff(assembly, {"fold":part})], [1])
        self.assertTrue(assembly["parts"][0]["pathSegments"][1]["candidateIds"])
