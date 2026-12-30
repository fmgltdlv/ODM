import numpy as np
from scipy.spatial import ConvexHull
from .types import BoxBounds, PolyBounds

def calculate_convex_hull_bounds(points):
    hull = ConvexHull(points)
    return PolyBounds(points[hull.vertices])

def box_from_point_and_size(center, width, height):
    return BoxBounds(center[0] - width / 2, center[0] + width / 2, center[1] - height / 2, center[1] + height / 2)

def box_from_cloud(point_cloud):
    xy = point_cloud.get_xy()
    x, y = xy[:, 0], xy[:, 1]
    x_min, x_max, y_min, y_max = x.min(), x.max(), y.min(), y.max()
    return BoxBounds(x_min, x_max, y_min, y_max)
