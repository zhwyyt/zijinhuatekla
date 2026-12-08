import unittest

from zijinhua_tekla.geometry_facts.face_measurements import face_area_facts


class FaceMeasurementTests(unittest.TestCase):
    def test_net_area_subtracts_inner_loop(self):
        face = dict(id="with-hole", normal=[0, 0, 1], loops=[
            dict(vertices=[[0, 0, 0], [10, 0, 0], [10, 10, 0], [0, 10, 0]]),
            dict(vertices=[[4, 4, 0], [6, 4, 0], [6, 6, 0], [4, 6, 0]]),
        ])

        facts = face_area_facts([face])

        self.assertEqual("READY", facts["state"])
        self.assertEqual(96, facts["faces"]["with-hole"]["areaMm2"])

    def test_invalid_face_has_scoped_unresolved_state(self):
        valid = dict(id="valid", normal=[0, 0, 1], loops=[
            dict(vertices=[[0, 0, 0], [2, 0, 0], [2, 2, 0], [0, 2, 0]])
        ])
        invalid = dict(id="invalid", normal=[0, 0, 0], loops=[
            dict(vertices=[[0, 0, 0], [2, 0, 0], [2, 2, 0]])
        ])

        facts = face_area_facts([valid, invalid])

        self.assertEqual("PARTIAL", facts["state"])
        self.assertEqual(4, facts["faces"]["valid"]["areaMm2"])
        self.assertEqual("UNRESOLVED", facts["faces"]["invalid"]["state"])


if __name__ == "__main__":
    unittest.main()
