import unittest

from opendm.shots import has_gps


class TestShots(unittest.TestCase):
    def test_has_gps(self):
        self.assertTrue(has_gps({'gps_accuracy': [3.0, 3.0, 6.0]}))
        self.assertTrue(has_gps({'gps_accuracy': [0.0, 0.0, 0.0]}))
        self.assertFalse(has_gps({'gps_accuracy': [999999.0, 999999.0, 999999.0]}))
        self.assertFalse(has_gps({'gps_accuracy': None}))
        self.assertFalse(has_gps({}))

    def test_has_gps_older_opensfm(self):
        self.assertTrue(has_gps({'gps_dop': 2.0}))
        self.assertFalse(has_gps({'gps_dop': 999999}))


if __name__ == '__main__':
    unittest.main()
