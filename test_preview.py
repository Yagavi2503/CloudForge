import unittest
from preview import layout


class NetworkTests(unittest.TestCase):
    def test_spread(self):
        rows = list(layout('10.8.0.0/16'))
        self.assertEqual([z for _, z, _ in rows], [1, 2, 1, 2])
        self.assertEqual(len(set(c for _, _, c in rows)), 4)
        self.assertEqual(rows[-1], ('private-2', 2, '10.8.3.0/24'))

    def test_invalid(self):
        for cidr in ['10.8.1.0/16', '10.8.0.0/24', '11.2.0.0/16']:
            with self.assertRaises(ValueError):
                list(layout(cidr))
