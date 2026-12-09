import copy
import math
import unittest

from zijinhua_tekla.geometry_facts.final_arc_features import CURVED_EDGE, explain_final_arcs


def strip(radii, *, straight=False, closed=False):
    step = 360 / len(radii) if closed else 12
    rim = [[r * math.cos(math.radians(i * step)), r * math.sin(math.radians(i * step))]
           for i, r in enumerate(radii)]
    if straight:
        rim.insert(0, [40, -12])
    pairs = [[[x, y, 0], [x, y, 16]] for x, y in rim]
    joins = list(zip(pairs, pairs[1:] + (pairs[:1] if closed else [])))
    faces = [{"id": f"F{i}", "originPartId": 77,
              "loops": [{"vertices": [a[0], a[1], b[1], b[0]]}]}
             for i, (a, b) in enumerate(joins)]
    edges = [{"id": f"E{i}", "start": pair[0], "end": pair[1], "apiType": CURVED_EDGE}
             for i, pair in enumerate(pairs) if closed or 0 < i < len(pairs) - 1]
    return {"faces": faces, "edges": edges}, pairs


class FinalArcTests(unittest.TestCase):
    def test_open_arc_excludes_tangent_straight_face_and_preserves_terminal(self):
        solid, pairs = strip([40] * 8, straight=True)
        solid["faces"].reverse()
        solid["edges"].reverse()
        original = copy.deepcopy(solid)
        report = explain_final_arcs(solid, [77, 999])
        self.assertEqual(solid, original)
        self.assertEqual(report["state"], "FITTED")
        feature, = report["features"]
        self.assertAlmostEqual(feature["radiusMm"], 40)
        self.assertEqual(feature["cutOperationIds"], [77])
        self.assertEqual(feature["adjacentExcludedFaceIds"], ["F0"])
        self.assertEqual(feature["faceIds"], [f"F{i}" for i in range(1, 8)])
        self.assertEqual({tuple(p) for p in feature["endEdge"]}, {tuple(p) for p in pairs[-1]})
        self.assertEqual(explain_final_arcs(solid)["state"], "NO_BOOLEAN_CUT_IN_SCOPE")

    def test_unrelated_cut_does_not_send_body_faces_to_fitting(self):
        solid, _ = strip([40] * 8)
        solid["faces"].append({"id": "F_cut", "originPartId": 88, "loops": []})
        report = explain_final_arcs(solid, [88])
        self.assertEqual(report["state"], "NO_MARKED_CUT_SEAMS")
        self.assertEqual(report["features"], [])
        self.assertEqual(report["unresolved"], [])

    def test_bent_non_circular_strip_is_unresolved(self):
        solid, _ = strip([40, 40, 42, 40, 38, 40, 41, 40])
        report = explain_final_arcs(solid, [77])
        self.assertEqual(report["features"], [])
        self.assertEqual(report["unresolved"][0]["reason"], "NOT_A_SINGLE_CIRCULAR_ARC")

    def test_full_ring_is_not_reported_as_open_arc(self):
        solid, _ = strip([40] * 12, closed=True)
        report = explain_final_arcs(solid, [77])
        self.assertEqual(report["features"], [])
        self.assertEqual(report["unresolved"][0]["reason"], "NOT_AN_OPEN_FACE_STRIP")
        self.assertEqual(len(report["unresolved"][0]["edgeIds"]), 12)

    def test_no_final_faces_cannot_create_cut_feature(self):
        report = explain_final_arcs({"faces": [], "edges": []}, [77])
        self.assertEqual(report["features"], [])

    def test_open_arc_followed_by_unusable_face_does_not_infer_a_terminal(self):
        solid, _ = strip([40] * 8)
        solid["faces"][-1]["loops"][0]["vertices"].append([0, 0, 8])
        report = explain_final_arcs(solid, [77])
        self.assertEqual(report["features"], [])
        self.assertEqual(report["state"], "REVIEW")
