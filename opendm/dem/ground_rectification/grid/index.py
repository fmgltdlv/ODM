import numpy as np

class CellIndex:
    """Finds the points within a (Manhattan) distance of a few positions.

    The points are sorted by square cell once, which is much faster than building
    a tree when there are millions of points and only some thousands of positions."""

    def __init__(self, xy, cell_size):
        self.xy = xy
        # Much faster by column than along an axis
        self.origin = np.array([xy[:, 0].min(), xy[:, 1].min()])
        # Never more cells than necessary, for sparse clouds that cover a large area
        extent = np.array([xy[:, 0].max(), xy[:, 1].max()]) - self.origin
        self.cell_size = max(float(cell_size), float(np.sqrt(max(extent[0], cell_size) * max(extent[1], cell_size) / 5e7)))

        cells = self.__cells(xy)
        self.shape = np.array([cells[:, 0].max(), cells[:, 1].max()]) + 1
        ids = cells[:, 0] * self.shape[1] + cells[:, 1]
        self.order = np.argsort(ids, kind='stable')
        count = np.bincount(ids, minlength=self.shape[0] * self.shape[1])
        self.start = np.concatenate(([0], np.cumsum(count)))

    def __cells(self, xy):
        return np.floor((xy - self.origin) / self.cell_size).astype(np.int64)

    def query_radius(self, positions, distance):
        """For each position, the sorted indices of the points that are not further than distance"""
        low = np.maximum(self.__cells(positions - distance), 0)
        high = np.minimum(self.__cells(positions + distance), self.shape - 1)

        result = []
        for position, (x0, y0), (x1, y1) in zip(positions, low, high):
            found = []
            if y0 <= y1:
                for x in range(x0, x1 + 1):
                    row = x * self.shape[1]
                    found.append(self.order[self.start[row + y0]:self.start[row + y1 + 1]])
            found = np.concatenate(found) if found else np.empty(0, dtype=np.int64)
            offset = np.abs(self.xy[found] - position)
            near = offset[:, 0] + offset[:, 1] <= distance
            result.append(np.sort(found[near]))
        return result

    def has_neighbor(self, positions, distance):
        """Whether there is a point that is not further than distance, for each position"""
        return np.array([len(found) > 0 for found in self.query_radius(positions, distance)], dtype=bool)
