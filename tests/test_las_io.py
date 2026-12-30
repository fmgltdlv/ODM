import os
import tempfile
import unittest
import numpy as np
from opendm.dem.ground_rectification.io.las_io import read_cloud, write_cloud
from opendm.dem.ground_rectification.point_cloud import PointCloud


class TestLasIO(unittest.TestCase):
    def test_write_and_read(self):
        n = 50
        values = np.arange(n, dtype=float)
        classes = np.arange(n) % 3
        color = (np.arange(n) % 250).astype(float)
        cloud = PointCloud.with_dimensions(values, values * 2, values / 10, classes, color, color + 1, color + 2)
        with tempfile.TemporaryDirectory() as tmp:
            # On Windows this path has backslashes
            path = os.path.join(tmp, "new cloud.laz")
            write_cloud({"scale_x": 0.001, "scale_y": 0.001, "scale_z": 0.001, "spatialreference": ""}, cloud, path)
            _, result = read_cloud(path)
        np.testing.assert_allclose(result.get_xy(), np.stack([values, values * 2], axis=1), atol=1e-3)
        np.testing.assert_allclose(result.get_z(), values / 10, atol=1e-3)
        np.testing.assert_array_equal(result.classification, classes)
        np.testing.assert_array_equal(result.rgb[:, 0], color)


if __name__ == '__main__':
    unittest.main()
