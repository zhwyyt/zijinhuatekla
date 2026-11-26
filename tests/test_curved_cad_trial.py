import copy
import importlib.util
import json
import math
from pathlib import Path
import unittest

OCP_AVAILABLE = importlib.util.find_spec("OCP") is not None
if OCP_AVAILABLE:
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeCylinder, BRepPrimAPI_MakeTorus
    from tools.curved_cad_trial import (analytic_section, compare_faceted_boundary, reconstruct_cut_candidate,
                                       reconstruct_rounded_rod_candidate, source_circle)
    from tools.planar_cad_trial import measure


def fixture(pid):
    return json.loads((Path(__file__).parent/f"fixtures/curved_cad/{pid}.json").read_text(encoding="utf-8"))


@unittest.skipUnless(OCP_AVAILABLE, "isolated OCP trial dependency required")
class CurvedCadTrialTests(unittest.TestCase):
    def test_circle_section_is_analytic_not_polygonized(self):
        shape = BRepPrimAPI_MakeCylinder(12.5, 50).Shape()
        edges = analytic_section(shape, [0., 0., 25.], [0., 0., 1.])
        self.assertEqual(1, len(edges))
        self.assertEqual("GeomAbs_CurveType.GeomAbs_Circle", edges[0]["curveType"])
        self.assertAlmostEqual(12.5, edges[0]["radiusMm"])
        self.assertAlmostEqual(25*math.pi, edges[0]["lengthMm"])

    def test_oblique_cylinder_section_preserves_ellipse(self):
        shape = BRepPrimAPI_MakeCylinder(4, 100).Shape()
        edges = analytic_section(shape, [0., 0., 50.], [0., .6, .8])
        ellipse = next(e for e in edges if "Ellipse" in e["curveType"])
        self.assertAlmostEqual(5, ellipse["majorRadiusMm"])
        self.assertAlmostEqual(4, ellipse["minorRadiusMm"])

    def test_torus_volume_matches_analytic_result(self):
        shape = BRepPrimAPI_MakeTorus(17, 4).Shape()
        self.assertAlmostEqual(2*math.pi**2*17*4**2, measure(shape, True), places=5)

    def test_actual_circular_cut_has_cylinder_and_retains_candidate_state(self):
        record = fixture('72805753')
        shape, result = reconstruct_cut_candidate(record)
        self.assertTrue(any('Cylinder' in s for s in result['surfaces']))
        self.assertLess(result['maxFinalVertexBoundaryDistanceMm'], .1)
        circle = next(op['proof'] for op in result['operations'] if op['circular'])
        self.assertAlmostEqual(12.5, circle['radiusMm'], places=5)
        self.assertEqual('NUMERICALLY_CIRCULAR_SOURCE_POINTS', circle['circleEvidence'])
        self.assertIn('PENDING', result['acceptance'])
        comparison = compare_faceted_boundary(shape, record, result['origin'])
        self.assertEqual('FACET_ANALYTIC_DISCREPANCY_EXCEEDS_0_1_MM', comparison['state'])
        self.assertIn('every exported face loop edge midpoint', comparison['sampleDomain'].lower())
        self.assertTrue(any('Cylinder' in surface for face in comparison['faceChecks']
                            for surface in face['nearestCandidateSurfaceCounts']))
        self.assertTrue(any(face['nearestSupportCounts'].get('BRepExtrema_IsInFace', 0)
                            for face in comparison['faceChecks']))

    def test_near_circle_is_explicit_candidate_not_exact_native_circle(self):
        _, result = reconstruct_cut_candidate(fixture('72806723'))
        circle = next(op['proof'] for op in result['operations'] if op['circular'])
        self.assertEqual('TOLERANCED_CIRCULAR_CANDIDATE', circle['circleEvidence'])
        self.assertGreater(circle['contourResidualMm'], .01)
        self.assertLess(result['maxFinalVertexBoundaryDistanceMm'], .1)

    def test_displaced_fourth_arc_point_is_not_silently_accepted(self):
        record = fixture('72805753')
        geometry = record['evidence']['value']['operations']['value'][1]['operativeGeometry']['value']
        contour = geometry['modelingContour']
        while isinstance(contour, dict) and 'status' in contour:
            contour = contour['value']
        contour[-1]['point'][0] += 2
        with self.assertRaisesRegex(ValueError, 'EXCEED_CIRCLE_BUDGET'):
            source_circle(geometry)

    def test_actual_rounded_rod_uses_parallel_offset_at_bends(self):
        _, result = reconstruct_rounded_rod_candidate(fixture('71776707'))
        self.assertAlmostEqual(4, result['radiusMm'], places=5)
        self.assertAlmostEqual(4, result['profileOffsetMm'], places=5)
        for actual, expected in zip(result['centerlineArcRadiiMm'], [13, 21, 13]):
            self.assertAlmostEqual(expected, actual, places=5)
        self.assertLess(result['maxFinalVertexBoundaryDistanceMm'], .01)
        self.assertTrue(any('Torus' in s for s in result['surfaces']))

    def test_profile_and_display_number_do_not_define_rod_radius(self):
        record = copy.deepcopy(fixture('71776707'))
        record['evidence']['value']['profile']['value'] = 'UNSPECIFIED'
        record['evidence']['value']['reports']['PART_POS']['value'] = 'RENAMED'
        _, result = reconstruct_rounded_rod_candidate(record)
        self.assertAlmostEqual(4, result['radiusMm'], places=5)


if __name__ == '__main__':
    unittest.main()
