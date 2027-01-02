import os
import tempfile
import unittest
from unittest import mock
import numpy as np
import rasterio
from opendm import gltf


class TestGltf(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = self.tmp.name

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, faces, dtype='uint8', newline="\n"):
        with open(os.path.join(self.dir, "m.mtl"), "w") as f:
            for i in range(2):
                f.write("newmtl mat%d\nmap_Kd t%d.png\n" % (i, i))
                with rasterio.open(os.path.join(self.dir, "t%d.png" % i), "w", driver="PNG",
                                   width=16, height=16, count=3, dtype=dtype) as dst:
                    dst.write(np.full((3, 16, 16), 50 * (i + 1), dtype=dtype))
        path = os.path.join(self.dir, "m.obj")
        with open(path, "w", newline=newline) as f:
            f.write("# comment\nmtllib m.mtl\n"
                    "v 0 0 1.5\nv 1 0 -2e-3\nv 1 1 0.1\nv 0 1 0\n"
                    "vt 0 0\nvt 1 0\nvt 0.25 1\n"
                    "vn 0 0 1\n" + faces)
        return path

    def test_faces_with_normals(self):
        for newline in ("\n", "\r\n"):
            obj = gltf.load_obj(self.write("usemtl mat0\nf 1/1/1 2/2/1 3/3/1\nusemtl mat1\nf 1/1/1 3/2/1 4/3/1\n"
                                           "usemtl mat0\nf 4/1/1 2/2/1 1/3/1", newline=newline), _info=lambda s: None)
            self.assertEqual(obj['vertices'].dtype, np.float32)
            np.testing.assert_array_equal(obj['vertices'],
                np.array([[0, 0, 1.5], [1, 0, -2e-3], [1, 1, 0.1], [0, 1, 0]], dtype=np.float32))
            np.testing.assert_array_equal(obj['uvs'], np.array([[0, 0], [1, 0], [0.25, 1]], dtype=np.float32))
            np.testing.assert_array_equal(obj['normals'], [[0, 0, 1]])
            np.testing.assert_array_equal(obj['faces']['mat0'], [[0, 1, 2, 0, 1, 2, 0, 0, 0], [3, 1, 0, 0, 1, 2, 0, 0, 0]])
            np.testing.assert_array_equal(obj['faces']['mat1'], [[0, 2, 3, 0, 1, 2, 0, 0, 0]])

    def test_faces_without_normals(self):
        obj = gltf.load_obj(self.write("usemtl mat1\nf 1/1 2/2 3/3\n"), _info=lambda s: None)
        np.testing.assert_array_equal(obj['faces']['mat1'], [[0, 1, 2, 0, 1, 2]])

    def test_materials_are_jpeg(self):
        for dtype in ('uint8', 'uint16'):
            obj = gltf.load_obj(self.write("usemtl mat0\nf 1/1 2/2 3/3\n", dtype), _info=lambda s: None)
            self.assertEqual(list(obj['materials']), ['mat0', 'mat1'])
            for m in obj['materials'].values():
                self.assertEqual(m[:3], b"\xff\xd8\xff")

    def test_export_is_all_or_nothing(self):
        glb = os.path.join(self.dir, "m.glb")
        with self.assertRaises(Exception):
            gltf.export_glb(self.write("usemtl other\nf 1/1 2/2 3/3\n"), glb, _info=lambda s: None)
        self.assertFalse(os.path.exists(glb))

        def stop(path, output, **kwargs):
            with open(output, "wb") as f:
                f.write(b"half")
            raise RuntimeError("stopped")

        with mock.patch.object(gltf, "obj2glb", stop), self.assertRaises(RuntimeError):
            gltf.export_glb("m.obj", glb)
        self.assertEqual([f for f in os.listdir(self.dir) if f.endswith(".glb")], [])

        gltf.export_glb(self.write("usemtl mat0\nf 1/1 2/2 3/3\n"), glb, draco_compression=False, _info=lambda s: None)
        self.assertEqual([f for f in os.listdir(self.dir) if f.endswith(".glb")], ["m.glb"])

    def test_missing_material(self):
        with self.assertRaises(Exception):
            gltf.load_obj(self.write("usemtl other\nf 1/1 2/2 3/3\n"), _info=lambda s: None)


if __name__ == '__main__':
    unittest.main()
