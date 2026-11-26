import unittest

import numpy as np

from zijinhua_tekla.classifiers.instance_directions import instance_directions, plate_normal
from zijinhua_tekla.classifiers.local_direction_groups import group_instance_candidates


def wall(pid, origin, across, height=600):
    w = np.asarray(across, float)
    up = np.array([0., 0., 1.])
    normal = np.cross(w, up)
    origin = np.array(origin, float)
    ring = np.array([origin, origin+w*1000, origin+w*1000+height*up, origin+height*up])
    back = ring+normal*20
    polygons = [ring, back[::-1]]
    polygons.extend([ring[i], back[i], back[(i+1)%4], ring[(i+1)%4]] for i in range(4))
    faces = []
    for i, poly in enumerate(polygons):
        p = np.array(poly)
        n = np.cross(p[1]-p[0], p[2]-p[0])
        faces.append(dict(id=f"F{i}", normal=(n/np.linalg.norm(n)).tolist(),
                          loops=[dict(vertices=p.tolist())]))
    return dict(id=pid, part="", assembly="box", family="轮廓板",
                frame=dict(origin=origin.tolist()), finalFaces=faces,
                native=dict(planeNormal=normal,contourFeatures=[
                    dict(point=p.tolist(),chamferType="CHAMFER_NONE") for p in ring]))


class InstanceDirectionTests(unittest.TestCase):
    def test_taper_keeps_direction_of_surviving_full_width_face(self):
        axis = np.array([.6, 0., .8])
        across = np.array([0., 1., 0.])
        normal = np.cross(axis, across)
        base = np.array([12000., 29000., 17000.])
        skin = np.array([base + axis*x + across*y for x,y in
                         [(0,0), (200,0), (200,200), (0,200)]])
        face = dict(normal=normal, loops=[dict(vertices=skin)])
        points = np.vstack((skin, skin+np.array([22.2,12.,12.,22.2])[:,None]*normal))
        midpoint = base + 100*axis
        direction, deviation = plate_normal(points, axis, [face], 22, 200, midpoint)
        self.assertAlmostEqual(abs(direction @ normal), 1.)
        self.assertAlmostEqual(deviation, .2)
        # A face outside the measured station cannot establish the direction.
        with self.assertRaisesRegex(ValueError, "unsupported"):
            plate_normal(points, axis, [face], 22, 200, midpoint+axis*200)

    def test_short_box_keeps_height_on_all_four_walls(self):
        walls = [wall(str(i), origin, axis) for i,(origin,axis) in enumerate([
            ([0,0,0],[1,0,0]), ([1000,0,0],[0,1,0]),
            ([1000,1000,0],[-1,0,0]), ([0,1000,0],[0,-1,0])])]
        for side in walls:
            reg = instance_directions(side)["regions"][0]
            self.assertEqual(sorted(c["spanMm"] for c in reg["candidates"]), [600,1000])
            self.assertEqual([c["spanMm"] for c in reg["candidates"] if abs(c["axis"][2])>.999], [600])
            self.assertTrue(all(abs(np.dot(reg["plateNormal"],c["axis"]))<1e-10 for c in reg["candidates"]))
        directions = [instance_directions(side) for side in walls]
        result = group_instance_candidates(walls, directions)
        vertical = next(g for g in result["groups"] if abs(g["direction"][2])>.999)
        self.assertEqual(vertical["parentCount"], 4)
        self.assertEqual(vertical["coverageMm"], 600)
        self.assertEqual(result["candidateCount"], 8)
        self.assertEqual(result, group_instance_candidates(walls[::-1], directions[::-1]))

    def test_rotated_square_has_two_equal_candidates(self):
        side = wall("square", [50000,40000,20000], [0.6,0.8,0], height=1000)
        side["native"]["contourFeatures"].reverse()
        reg = instance_directions(side)["regions"][0]
        np.testing.assert_allclose([c["spanMm"] for c in reg["candidates"]], [1000,1000])
        self.assertAlmostEqual(np.dot(*(c["axis"] for c in reg["candidates"])), 0)

    def test_beam_modelled_along_width_keeps_short_height(self):
        side=wall("p", [0,0,0], [1,0,0])
        side.update(family="直板",segments=[])
        side["native"]=dict(profile="PL20*600",pathStart=[0,0,0],pathEnd=[1000,0,0])
        reg=instance_directions(side)["regions"][0]
        self.assertEqual([c["spanMm"] for c in reg["candidates"]], [1000,600])
        self.assertAlmostEqual(abs(reg["candidates"][1]["axis"][2]),1)

    def test_trimmed_corner_does_not_remove_the_two_plate_directions(self):
        side = wall("plate", [0,0,0], [1,0,0])
        side.update(family="直板", segments=[])
        side["native"] = dict(profile="PL20*600", pathStart=[0,0,0], pathEnd=[1000,0,0])
        for face in side["finalFaces"]:
            for p in face["loops"][0]["vertices"]:
                if p == [0,-20,0]:
                    p[1] -= .16
        reg = instance_directions(side)["regions"][0]
        self.assertAlmostEqual(reg["thicknessExtentDeviationMm"], .16)
        self.assertAlmostEqual(abs(reg["plateNormal"][1]), 1)
        self.assertEqual([c["spanMm"] for c in reg["candidates"]], [1000,600])
        side["native"]["profile"] = "PL50*600"
        reg = instance_directions(side)["regions"][0]
        self.assertAlmostEqual(abs(reg["plateNormal"][1]), 1)
        self.assertEqual([c["spanMm"] for c in reg["candidates"]], [1000,600])
