import unittest
import numpy as np
from opendm.dem.ground_rectification.grid.index import CellIndex


class TestCellIndex(unittest.TestCase):
    def test_same_as_checking_every_point(self):
        rng = np.random.default_rng(1)
        xy = np.concatenate([rng.uniform(0, 100, (2000, 2)), rng.uniform(40, 45, (2000, 2)), [[50., 50.]] * 3]) + [600000, 4000000]
        positions = rng.uniform(-10, 110, (300, 2)) + [600000, 4000000]
        for cell_size in (0.5, 5, 500):
            index = CellIndex(xy, cell_size)
            for distance in (0.3, 5, 20):
                expected = [np.flatnonzero(np.abs(xy - p).sum(axis=1) <= distance) for p in positions]
                for a, b in zip(index.query_radius(positions, distance), expected):
                    np.testing.assert_array_equal(a, b)
                np.testing.assert_array_equal(index.has_neighbor(positions, distance), [len(e) > 0 for e in expected])

    def test_single_point(self):
        index = CellIndex(np.array([[3., 4.]]), 5)
        np.testing.assert_array_equal(index.has_neighbor(np.array([[3., 4.], [100., 4.]]), 1), [True, False])


if __name__ == '__main__':
    unittest.main()
