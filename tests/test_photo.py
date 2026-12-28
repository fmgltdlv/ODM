import unittest
import os
import shutil

import numpy as np

from opendm import context  # adds opensfm to the path
from opendm.photo import ODM_Photo, gimbal_to_nadir_ypr
from opensfm.geometry import rotation_from_opk


class TestPhoto(unittest.TestCase):
    def setUp(self):
        pass

    def test_jpeg_xl(self):
        photo = ODM_Photo("tests/assets/test_0001.jxl")
        self.assertEqual(photo.width, 1280)
        self.assertEqual(photo.height, 1024)
        self.assertEqual(photo.camera_make, "Lab 308")
        self.assertEqual(photo.camera_model, "Smart Pilot Cam")
        self.assertEqual(photo.orientation, 1)
        self.assertEqual(photo.utc_time, 1755297953000.0)
        self.assertEqual(photo.latitude, 44.058116008051655)
        self.assertEqual(photo.longitude, -121.31559406946837)
        self.assertEqual(photo.altitude, 2019.845)
        self.assertEqual(photo.yaw, 105.780071)
        self.assertEqual(photo.pitch, 40)
        self.assertEqual(photo.roll, 0)

    def _camera_axes(self, yaw, pitch, roll):
        # Directions (east, north, up) of the view and of the top of the image
        photo = ODM_Photo("tests/assets/test_0001.jxl")
        photo.yaw, photo.pitch, photo.roll = yaw, pitch, roll
        photo.compute_opk()
        rotation = rotation_from_opk(*np.radians([photo.omega, photo.phi, photo.kappa]))
        return rotation.T.dot([0, 0, 1]), rotation.T.dot([0, -1, 0])

    def test_opk_nadir(self):
        for yaw, top in ((0, [0, 1, 0]), (90, [1, 0, 0]), (180, [0, -1, 0]), (270, [-1, 0, 0])):
            view, image_top = self._camera_axes(yaw, 0, 0)
            np.testing.assert_allclose(view, [0, 0, -1], atol=1e-6)
            np.testing.assert_allclose(image_top, top, atol=1e-6)

    def test_opk_oblique(self):
        # 45 degrees down, looking east
        view, _ = self._camera_axes(*gimbal_to_nadir_ypr(90, -45, 0))
        np.testing.assert_allclose(view, [np.sqrt(0.5), 0, -np.sqrt(0.5)], atol=1e-6)

    def test_gimbal_roll_180(self):
        # Looking down, both describe the same orientation
        expected = self._camera_axes(*gimbal_to_nadir_ypr(10.3, -90, 0))
        for actual, axis in zip(self._camera_axes(*gimbal_to_nadir_ypr(-169.7, -90, 180)), expected):
            np.testing.assert_allclose(actual, axis, atol=1e-6)
        np.testing.assert_allclose(expected[0], [0, 0, -1], atol=1e-6)

    def _gps_std(self, xy_stddev, z_stddev, gps_accuracy=None):
        # Return the gps block to_opensfm_exif() builds for the given stored stddev.
        photo = ODM_Photo("tests/assets/test_0001.jxl")
        photo.gps_xy_stddev = xy_stddev
        photo.gps_z_stddev = z_stddev
        return photo.to_opensfm_exif(gps_accuracy=gps_accuracy)["gps"]

    def test_gps_std_per_axis(self):
        # Horizontal and vertical are passed through independently.
        gps = self._gps_std(0.03, 0.05)
        self.assertAlmostEqual(gps["latitude_std"], 0.03)
        self.assertAlmostEqual(gps["longitude_std"], 0.03)
        self.assertAlmostEqual(gps["altitude_std"], 0.05)
        self.assertAlmostEqual(gps["dop"], 0.05)

    def test_gps_std_equal_axes(self):
        # Equal values stay equal, no vertical multiplier.
        gps = self._gps_std(0.05, 0.05)
        self.assertAlmostEqual(gps["latitude_std"], 0.05)
        self.assertAlmostEqual(gps["altitude_std"], 0.05)

    def test_gps_std_missing_vertical(self):
        # Missing vertical defaults to 3x horizontal.
        gps = self._gps_std(0.03, None)
        self.assertAlmostEqual(gps["latitude_std"], 0.03)
        self.assertAlmostEqual(gps["altitude_std"], 0.09)

    def test_gps_std_from_gps_accuracy(self):
        # No stored values: use gps_accuracy, vertical is 3x.
        gps = self._gps_std(None, None, gps_accuracy=2.0)
        self.assertAlmostEqual(gps["latitude_std"], 2.0)
        self.assertAlmostEqual(gps["altitude_std"], 6.0)

    def test_gps_std_default(self):
        # No stored values and no gps_accuracy: default to 10.0, vertical is 3x.
        gps = self._gps_std(None, None)
        self.assertAlmostEqual(gps["latitude_std"], 10.0)
        self.assertAlmostEqual(gps["altitude_std"], 30.0)

if __name__ == '__main__':
    unittest.main()