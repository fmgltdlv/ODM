import os
import shutil
import tempfile
import unittest
from unittest import mock

import numpy as np
from osgeo import gdal, ogr, osr

from opendm import cropper
from opendm.cropper import Cropper

OPTIONS = {'TILED': 'YES', 'COMPRESS': 'DEFLATE', 'BLOCKXSIZE': 256, 'BLOCKYSIZE': 256, 'NUM_THREADS': 2}


class TestCropper(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.raster = os.path.join(self.dir, 'ortho.tif')
        self.cutline = os.path.join(self.dir, 'cutline.gpkg')
        self.srs = osr.SpatialReference()
        self.srs.ImportFromEPSG(32611)

    def tearDown(self):
        shutil.rmtree(self.dir)

    def write(self, bands, dtype=gdal.GDT_Byte, half_transparent=False, extent=(0, 0)):
        opaque = 65535 if dtype == gdal.GDT_UInt16 else 255
        rng = np.random.RandomState(1)
        pixels = rng.randint(1, opaque, (bands, 700, 500)).astype(np.uint16)
        pixels[-1] = np.where(rng.rand(700, 500) > 0.1, opaque, 0)
        if half_transparent:
            pixels[-1, 300:310] = opaque // 2
        out = gdal.GetDriverByName('GTiff').Create(self.raster, 500, 700, bands, dtype,
                                                      options=['PHOTOMETRIC=RGB', 'ALPHA=YES'] if bands == 4 else [])
        out.SetSpatialRef(self.srs)
        out.SetGeoTransform((600000.123, 0.05, 0, 4000000.456, 0, -0.05))
        out.GetRasterBand(bands).SetColorInterpretation(gdal.GCI_AlphaBand)
        out.WriteArray(pixels)
        out = None

        points = [(3.21, -2.07), (22.4 + extent[0], -6.3), (17.77, -31.9), (8.02, -29.03)]
        ds = ogr.GetDriverByName('GPKG').CreateDataSource(self.cutline)
        layer = ds.CreateLayer('bounds', self.srs, ogr.wkbPolygon)
        ring = ogr.Geometry(ogr.wkbLinearRing)
        for x, y in points + points[:1]:
            ring.AddPoint_2D(600000.123 + x, 4000000.456 + y)
        polygon = ogr.Geometry(ogr.wkbPolygon)
        polygon.AddGeometry(ring)
        feature = ogr.Feature(layer.GetLayerDefn())
        feature.SetGeometry(polygon)
        layer.CreateFeature(feature)
        feature = layer = ds = None

    def crop(self, **kwargs):
        """Crop a copy, return the pixels and the position"""
        copy = os.path.join(self.dir, 'copy.tif')
        for f in [copy, os.path.join(self.dir, 'copy.original.tif')]:
            if os.path.exists(f):
                os.remove(f)
        shutil.copy(self.raster, copy)
        with mock.patch.object(cropper, 'run', wraps=cropper.run) as run:
            Cropper.crop(self.cutline, copy, OPTIONS, warp_options=['-dstalpha'], **kwargs)
        ds = gdal.Open(copy)
        self.colors = [ds.GetRasterBand(b).GetColorInterpretation() for b in range(1, ds.RasterCount + 1)]
        return ds.ReadAsArray(), ds.GetGeoTransform(), run.called

    def compare(self, warped):
        pixels, position, used_gdalwarp = self.crop()
        self.assertEqual(used_gdalwarp, warped)
        colors = self.colors
        with mock.patch.object(cropper, 'crop_on_same_grid', return_value=False):
            expected, expected_position, _ = self.crop()
        self.assertEqual(colors, self.colors)
        np.testing.assert_array_equal(pixels, expected)
        np.testing.assert_allclose(position, expected_position, rtol=1e-9)
        self.assertTrue((pixels[-1] != 0).any() and (pixels[-1] == 0).any())

    def test_rgb(self):
        self.write(4)
        self.compare(False)

    def test_16_bit(self):
        self.write(6, gdal.GDT_UInt16)
        self.compare(False)

    def test_half_transparent(self):
        self.write(4, half_transparent=True)
        self.compare(True)

    def test_cutline_larger_than_raster(self):
        self.write(4, extent=(10, 0))
        self.compare(True)

    def test_keep_original(self):
        self.write(4)
        self.crop(keep_original=False)
        self.assertFalse(os.path.exists(os.path.join(self.dir, 'copy.original.tif')))


if __name__ == '__main__':
    unittest.main()
