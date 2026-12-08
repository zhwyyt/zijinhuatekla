import unittest

import numpy as np

from zijinhua_tekla.geometry_facts.curved_path import measure_curved_path
from zijinhua_tekla.geometry_facts.planar_shell import prepare_faces


def sector_faces(angles):
    rings = [np.array([[r*np.cos(a), r*np.sin(a), z] for r,z in
                       [(98,-3),(102,-3),(102,3),(98,3)]]) for a in angles]
    polygons = [rings[0], rings[-1]]
    for a,b in zip(rings,rings[1:]):
        for i in range(4):
            j = (i+1)%4
            polygons.append(np.array([a[i],a[j],b[j],b[i]]))
    return [dict(id=str(i), normal=np.cross(r[1]-r[0],r[2]-r[0]).tolist(),
                 loops=[dict(vertices=r.tolist())]) for i,r in enumerate(polygons)]


def measured(faces, sweep=np.pi/2):
    shell = prepare_faces(faces)
    controls = [[100*np.cos(a),100*np.sin(a),0] for a in [0,sweep/2,sweep]]
    part = dict(native=dict(contourPoints=controls), localGeometry=dict(materialVertices=shell["points"]),
                segments=[dict(kind="三点圆弧", controls=[0,1,2],radiusMm=100)])
    return measure_curved_path(part,shell["faces"])


class CurvedPathTests(unittest.TestCase):
    def test_quarter_circle_has_one_continuous_run(self):
        fact = measured(sector_faces(np.linspace(0,np.pi/2,17)))
        self.assertEqual(fact["state"], "CONTINUOUS")
        self.assertAlmostEqual(fact["supportMm"], 50*np.pi, places=4)
        self.assertEqual(fact["axis"]["bendCount"], 0)

    def test_major_arc_excludes_material_on_the_opposite_radius(self):
        sweep = 1.5*np.pi
        fact = measured(sector_faces(np.linspace(0,sweep,50)), sweep)
        self.assertEqual(fact["state"], "CONTINUOUS")
        self.assertAlmostEqual(fact["supportMm"], 100*sweep, places=4)
        self.assertTrue(all(s["material"]["type"] == "Polygon" for s in fact["stations"]))

    def test_two_closed_solids_with_same_instance_and_a_narrow_gap(self):
        # Both solids share the same declared arc. A 0.2 mm gap is smaller
        # than a regular 100 mm sampling interval.
        faces = sector_faces(np.linspace(0,.60,9)) + sector_faces(np.linspace(.602,np.pi/2,11))
        fact = measured(faces)
        self.assertEqual(fact["state"], "REVIEW")
        self.assertIn("共边", fact["reason"])
