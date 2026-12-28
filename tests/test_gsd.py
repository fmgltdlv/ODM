import json
import os
import tempfile
import unittest

from opendm import gsd


class TestGsd(unittest.TestCase):
    def reconstruction(self, shot={'gps_accuracy': [3.0, 3.0, 6.0]}):
        """A camera 100 m above flat ground, looking down: the GSD is 2.5 cm"""
        points = {str(i): {'coordinates': [i % 5, i // 5, 0.0]} for i in range(25)}
        data = [{
            'cameras': {'c': {'focal': 1.0, 'width': 4000, 'height': 3000}},
            'shots': {'a.jpg': dict(shot, camera='c', rotation=[3.141592653589793, 0, 0], translation=[0, 0, 100.0])},
            'points': points,
        }]
        fd, path = tempfile.mkstemp(suffix='.json')
        with os.fdopen(fd, 'w') as f:
            json.dump(data, f)
        self.addCleanup(os.remove, path)
        return path

    def test_cap_resolution(self):
        r = self.reconstruction()
        self.assertAlmostEqual(gsd.opensfm_reconstruction_average_gsd(r), 2.5)
        self.assertAlmostEqual(gsd.cap_resolution(0.1, r), 2.25)
        self.assertEqual(gsd.cap_resolution(5, r), 5)
        self.assertEqual(gsd.cap_resolution(0.1, r, ignore_gsd=True), 0.1)

    def test_best_resolution(self):
        r = self.reconstruction()
        for requested in (0.1, 5, 50):
            self.assertAlmostEqual(gsd.cap_resolution(requested, r, ignore_resolution=True), 2.25)

    def test_no_gps(self):
        r = self.reconstruction(shot={})
        self.assertEqual(gsd.cap_resolution(5, r), 5)
        self.assertAlmostEqual(gsd.cap_resolution(5, r, ignore_resolution=True), 2.25)


if __name__ == '__main__':
    unittest.main()
