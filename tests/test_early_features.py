import json
import os
import shutil
import tempfile
import unittest

import numpy as np
from PIL import Image

from opendm import context
from opendm.early_features import EarlyFeatures, get_feature_process_size, settings_hash, use_early_features
from opensfm.dataset import DataSet


class TestEarlyFeatures(unittest.TestCase):
    def setUp(self):
        self.project = tempfile.mkdtemp()
        self.images = os.path.join(self.project, "images")
        os.mkdir(self.images)
        for i in range(3):
            self.make_photo(i)

    def tearDown(self):
        shutil.rmtree(self.project, ignore_errors=True)

    def photo(self, i):
        return os.path.join(self.images, "%s.jpg" % i)

    def make_photo(self, i, seed=None):
        rng = np.random.default_rng(i if seed is None else seed)
        blocks = rng.integers(0, 255, (30, 40, 3), dtype=np.uint8)
        Image.fromarray(blocks).resize((640, 480), Image.BICUBIC).save(self.photo(i))

    def make_task(self, min_num_features=500, extra=""):
        osfm = os.path.join(self.project, "opensfm")
        shutil.rmtree(osfm, ignore_errors=True)
        os.makedirs(os.path.join(osfm, "exif"))
        photos = [self.photo(i) for i in range(3)]
        with open(os.path.join(osfm, "image_list.txt"), "w") as f:
            f.write("\n".join(photos))
        with open(os.path.join(osfm, "config.yaml"), "w") as f:
            f.write("use_exif_size: no\nfeature_process_size: 640\nfeature_min_frames: %s\nprocesses: 1\n"
                    "matcher_type: FLANN\nsift_peak_threshold: 0.066\nfeature_type: SIFT\nbundle_use_gps: no\n%s" % (min_num_features, extra))
        with open(os.path.join(osfm, "camera_models.json"), "w") as f:
            f.write(json.dumps({"c": {"projection_type": "brown", "width": 640, "height": 480, "focal_x": 0.8, "focal_y": 0.8,
                                      "c_x": 0, "c_y": 0, "k1": 0, "k2": 0, "p1": 0, "p2": 0, "k3": 0}}))
        for p in photos:
            with open(os.path.join(osfm, "exif", os.path.basename(p) + ".exif"), "w") as f:
                f.write(json.dumps({"camera": "c", "width": 640, "height": 480}))
        return osfm

    def extract(self):
        EarlyFeatures(self.project, "sift", "high", 500, 2).watch(self.images, once=True)

    def test_same_photos_and_settings(self):
        self.extract()
        osfm = self.make_task()
        self.assertEqual(use_early_features(osfm), 3)
        self.assertTrue(DataSet(osfm).load_features("0.jpg").points.shape[0] > 0)

    def test_gpu_matching_and_undistortion(self):
        self.extract()
        osfm = self.make_task(extra="matching_use_gpu: yes\nundistort_use_gpu: yes\n")
        self.assertEqual(use_early_features(osfm), 3)

    def test_replaced_photo(self):
        self.extract()
        self.make_photo(1, seed=99)
        osfm = self.make_task()
        self.assertEqual(use_early_features(osfm), 2)
        self.assertFalse(DataSet(osfm).features_exist("1.jpg"))

    def test_other_settings(self):
        self.extract()
        self.assertEqual(use_early_features(self.make_task(min_num_features=600)), 0)

    def test_masks(self):
        self.extract()
        osfm = self.make_task()
        with open(os.path.join(osfm, "mask_list.txt"), "w") as f:
            f.write("0.jpg mask.png\n")
        self.assertEqual(use_early_features(osfm), 0)

    def test_incomplete_photo(self):
        with open(self.photo(2), "rb") as f:
            data = f.read()
        with open(self.photo(2), "wb") as f:
            f.write(data[:len(data) // 2])
        self.extract()
        with open(self.photo(2), "wb") as f:
            f.write(data)
        self.assertEqual(use_early_features(self.make_task()), 2)

    def test_unknown_setting(self):
        self.assertNotEqual(settings_hash({"a": 1}), settings_hash({"a": 1, "new": 2}))
        self.assertEqual(settings_hash({"a": 1}), settings_hash({"a": 1, "processes": 2}))

    def test_feature_process_size(self):
        self.assertEqual(get_feature_process_size((5280, 3956), "high"), 2640)
        self.assertEqual(get_feature_process_size((640, 480), "high"), 640)
        self.assertEqual(get_feature_process_size((9504, 6336), "ultra"), 4480)


if __name__ == '__main__':
    unittest.main()
