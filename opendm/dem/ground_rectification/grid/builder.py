import numpy as np
from .index import CellIndex

EPSILON = 0.00001

def build_grid(bounds, point_cloud, distance, index=None):
    """First, a 2D grid is built with a distance of 'distance' between points, inside the given bounds.
       Then, only points that don't have a point cloud neighbour closer than 'distance' are left. The rest are filtered out.
       An index of the points in the cloud can be given, if there is one already."""

    # Generate a grid of 2D points inside the bounds, with a distance of 'distance' between them
    grid = __build_grid(bounds, distance)

    # Filter out grid points outside the bounds (makes sense if bounds are not squared)
    grid_inside = bounds.keep_points_inside(grid)

    # Filter out the grid points that have a neighbor  closer than 'distance' from the given point cloud
    return __calculate_lonely_points(grid_inside, index if index is not None else CellIndex(point_cloud.get_xy(), distance), distance)

def __build_grid(bounds, distance):
    x_min, x_max, y_min, y_max = bounds.corners()
    grid = [[x, y] for x in np.arange(x_min, x_max + distance, distance) for y in np.arange(y_min, y_max + distance, distance)]
    return np.array(grid)

def __calculate_lonely_points(grid, index, distance):
    # Return only the points in the grid that don't have a neighbor in the original ground cloud
    return grid[~index.has_neighbor(grid, distance - EPSILON)]
