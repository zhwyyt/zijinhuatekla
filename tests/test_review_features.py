import unittest

import numpy as np

from zijinhua_tekla.classifiers.review_features import _cut_section, _holes, _shape


def face(identity, normal, points):
    return dict(id=identity, normal=normal, loops=[dict(vertices=points)])


class ReviewFeatureTest(unittest.TestCase):
    def test_thickness_slope_is_detected_from_its_two_point_cross_section(self):
        bevel = face("slope", [1, 0, 1], [[0, 0, 0], [0, 100, 0],
                                              [-8, 100, 8], [-8, 0, 8]])
        self.assertEqual(_cut_section(bevel, np.array([0., 0., 1.]), (0, 10)),
                         "切深 8.0、退让 8.0、钝边 2.0 mm")

    def test_square_end_face_is_not_a_thickness_bevel(self):
        cap = face("cap", [1, 0, 0], [[0, 0, 0], [0, 100, 0],
                                          [0, 100, 10], [0, 0, 10]])
        self.assertIsNone(_cut_section(cap, np.array([0., 0., 1.]), (0, 10)))

    def test_face_with_nonuniform_thickness_profile_is_not_auto_labeled(self):
        face_with_transition = face("transition", [1, 0, 1],
                                    [[0, 0, 0], [0, 100, 0], [-8, 100, 8],
                                     [-8, 50, 8], [-2, 50, 2], [-2, 0, 2]])
        self.assertEqual(_cut_section(face_with_transition, np.array([0., 0., 1.]),
                                      (0, 10)), "待复核")

    def test_stud_groups_are_excluded_from_holes_and_unlocated_markers(self):
        group = dict(id=71, boltSizeMm=19, toleranceMm=2,
                     holeType="HOLE_TYPE_SLOTTED", positions=[[1, 2, 3]])
        part = dict(openings=[], boltGroups=[group], finalFaces=[])
        self.assertEqual(_holes(part, {}, {71}), ("无孔", dict(rims=[], bolts=[], unlocated=0)))

    def test_hole_inside_rectangular_plate_does_not_change_outline_class(self):
        plate = face("land", [0, 0, 1], [[0, 0, 0], [80, 0, 0], [80, 40, 0], [0, 40, 0]])
        plate["loops"].append(dict(vertices=[[10, 10, 0], [15, 10, 0],
                                               [15, 15, 0], [10, 15, 0]]))
        from zijinhua_tekla.classifiers.review_features import _shape
        self.assertEqual(_shape(dict(finalFaces=[plate]), np.array([0., 0., 1.])), "方块")
        plate["loops"][0]["vertices"][0:1] = [[0, 4, 0], [4, 0, 0]]
        self.assertEqual(_shape(dict(finalFaces=[plate]), np.array([0., 0., 1.])), "异形")
