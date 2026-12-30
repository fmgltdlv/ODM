import os
import tempfile
import threading
import unittest
from types import SimpleNamespace
from unittest import mock
import numpy as np
from opendm import concurrency, ogctiles, point_cloud


class TestExports(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = self.tmp.name

    def tearDown(self):
        self.tmp.cleanup()

    def path(self, name):
        return os.path.join(self.dir, name)

    def write_ply(self, points, fmt="binary_little_endian"):
        names = {'<f4': 'float', '<f8': 'double', '|u1': 'uchar'}
        header = "ply\nformat %s 1.0\ncomment property float q\nelement vertex %s\n" % (fmt, len(points))
        header += "".join("property %s %s\n" % (names[points.dtype[n].str], n) for n in points.dtype.names) + "end_header\n"
        with open(self.path("p.ply"), "wb") as f:
            f.write(header.encode())
            points.tofile(f)
        return self.path("p.ply")

    def test_points_with_normals(self):
        fields = ['x', 'y', 'z', 'nx', 'ny', 'nz']
        points = np.zeros(25, dtype=[('red', 'u1')] + [(n, '<f4') for n in fields] + [('views', 'u1')])
        for i, n in enumerate(fields):
            points[n] = np.arange(25) * (i + 1) + 0.1
        self.assertTrue(point_cloud.export_points_with_normals(self.write_ply(points), self.path("p.bnpts"), chunk_size=10))
        written = np.fromfile(self.path("p.bnpts"), '<f4').reshape(-1, 6)
        np.testing.assert_array_equal(written, np.stack([points[n] for n in fields], axis=1))

    def test_points_not_supported(self):
        points = np.zeros(3, dtype=[(n, '<f4') for n in 'xyz'])
        self.assertFalse(point_cloud.export_points_with_normals(self.write_ply(points), self.path("p.bnpts")))
        points = np.zeros(3, dtype=[(n, '<f4') for n in ('x', 'y', 'z', 'nx', 'ny', 'nz')])
        self.assertFalse(point_cloud.export_points_with_normals(self.write_ply(points, "ascii"), self.path("p.bnpts")))
        self.assertFalse(os.path.exists(self.path("p.bnpts")))

    def export(self, outputs, run, enough_memory=True):
        args = SimpleNamespace(pc_csv=True, pc_las=True, pc_ept=False, pc_copc=False, max_concurrency=2)
        tree = SimpleNamespace(odm_georeferencing=self.dir, odm_georeferencing_model_laz=self.path("m.laz"),
                               odm_georeferencing_model_las=self.path("m.las"), odm_georeferencing_xyz_file=self.path("m.csv"))
        with mock.patch.object(point_cloud.system, 'run', run), \
             mock.patch.object(point_cloud, 'has_memory_for', lambda *a: enough_memory):
            point_cloud.export_to_formats(args, tree, False, outputs)
            pending = os.path.isfile(point_cloud.exports_pending_file(tree))
            concurrency.wait_for_background_task(outputs or {})
        return pending, os.path.isfile(point_cloud.exports_pending_file(tree))

    def test_exports_in_background(self):
        both = threading.Barrier(2, timeout=20)
        proceed = threading.Event()
        def run(cmd):
            both.wait() # only returns if they run at the same time
            proceed.wait(20)
        threading.Timer(0.5, proceed.set).start()
        self.assertEqual(self.export({}, run), (True, False))

    def test_exports_with_little_memory(self):
        commands = []
        self.assertEqual(self.export({}, commands.append, enough_memory=False), (False, False))
        self.assertEqual(len(commands), 2)

    def test_tiles_directory_is_complete(self):
        output = os.path.join(self.dir, "3d_tiles", "model")
        def build(content, success):
            def f(path):
                os.mkdir(path)
                with open(os.path.join(path, content), "w"):
                    pass
                return success
            return f
        ogctiles.build_in_place(build("a", False), output, False)
        self.assertEqual(os.listdir(os.path.dirname(output)), [])
        ogctiles.build_in_place(build("b", True), output, False)
        ogctiles.build_in_place(build("c", True), output, False)
        self.assertEqual(os.listdir(output), ["b"])
        ogctiles.build_in_place(build("c", True), output, True)
        self.assertEqual(os.listdir(output), ["c"])
        self.assertEqual(os.listdir(os.path.dirname(output)), ["model"])


if __name__ == '__main__':
    unittest.main()
