import json
from pathlib import Path
import unittest

import numpy as np

from test_native_section_trial import prism, rectangle
from zijinhua_tekla.classifiers.native_section_trial import prepare_part
from zijinhua_tekla.classifiers.local_direction_groups import analyze_local_direction_groups, group_local_members


class LocalDirectionGroupTests(unittest.TestCase):
    def test_real_fold_uses_two_local_ranges_not_two_whole_parents(self):
        raw = json.loads((Path(__file__).parent/'fixtures/local_plate_geometry/t3-p-4918.json').read_text(encoding='utf-8'))
        part = prepare_part(raw['partId'], raw['evidence'])
        result = analyze_local_direction_groups([part])
        self.assertEqual(2, len(result['groups']))
        for group in result['groups']:
            self.assertEqual([part['partId']], group['supportIds'])
            whole_span = np.ptp((part['points']-group['origin']) @ group['direction'])
            self.assertLess(group['coverageMm'], whole_span-500)
        self.assertFalse(result['bodyGroupingAllowed'])
        self.assertEqual('BLOCKED_PENDING_SELECTED_SAMPLE_ACCEPTANCE', result['downstreamState'])

    def test_same_parent_is_counted_once_and_overlapping_intervals_are_unioned(self):
        members = [{'localSegmentId': f'p:{i}', 'parentPartId': 'p', 'direction': np.array([0., 0., 1.]),
                    'projectedSpanMm': 100, 'points': np.array([[0, 0, start], [0, 0, start+100]]),
                    'broadFaceIds': []} for i, start in enumerate([0, 50])]
        group = group_local_members(members, np.zeros(3))[0]
        self.assertEqual(2, group['segmentCount'])
        self.assertEqual(1, group['parentCount'])
        self.assertAlmostEqual(150, group['coverageMm'])
        self.assertEqual([[0, 150]], group['parentCoverage'][0]['intervals'])

    def test_missing_unsupported_and_square_have_explicit_accounting(self):
        parts = [{'partId': 'missing', 'state': 'UNRESOLVED', 'reason': 'UNAVAILABLE'},
                 prepare_part('square', prism('square', rectangle(0, 0, 200, 200), length=10)),
                 prepare_part('taper', prism('taper', [(0, 0), (100, 0), (100, 10), (0, 20)], length=2000))]
        result = analyze_local_direction_groups(parts)
        self.assertEqual({'missing', 'square', 'taper'}, {r['partId'] for r in result['rows']})
        self.assertEqual(3, len(result['unresolved']))
        self.assertEqual([], result['groups'])
        self.assertEqual('PENDING_VALIDATION', result['stepAcceptance'])

    def test_order_and_display_number_do_not_change_groups(self):
        parts = [prepare_part(pid, prism(pid, rectangle(0, 0, 10, 20), length=100,
                                         shift=np.array([0, 0, offset]))) for pid, offset in [('a', 0), ('b', 200)]]
        original = analyze_local_direction_groups(parts)['groups']
        for p in parts:
            p['position'] = 'RENAMED'
        self.assertEqual(original, analyze_local_direction_groups(parts[::-1])['groups'])

    def test_reverse_direction_is_same_group(self):
        members = [{'localSegmentId': f'p:{i}', 'parentPartId': str(i), 'direction': np.array([0., 0., sign]),
                    'projectedSpanMm': 100, 'points': np.array([[0, 0, 0], [0, 0, 100]]),
                    'broadFaceIds': []} for i, sign in enumerate([1, -1])]
        self.assertEqual(1, len(group_local_members(members, np.zeros(3))))


if __name__ == '__main__':
    unittest.main()
