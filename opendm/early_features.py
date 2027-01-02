"""
Find the features of photos before a task starts, for example while the rest of the
photos is still being uploaded. See scripts/early_features.py

Features only depend on the contents of a photo and on some settings, and they are saved
under a hash of both. If a photo or a setting is different when the task starts, then
nothing matches and the features are extracted as usual.
"""

import glob
import hashlib
import json
import os
import shutil
import time
from concurrent.futures import ThreadPoolExecutor

from opendm import log
from opendm import context
from opensfm import features_processing, io as opensfm_io
from opensfm.dataset import DataSet

EARLY_FEATURES_DIR = "early_features"
STOP_FILE = "stop"

# Settings that do not change the features. Any other difference, also in
# a setting that does not exist yet, makes the early features unusable.
UNRELATED_SETTINGS = [
    'processes', 'io_processes', 'mem_ratio', 'mem_ceiling',
    'flann_algorithm', 'matching_gps_neighbors', 'matching_gps_distance', 'matching_graph_rounds',
    'matching_order_neighbors', 'optimize_camera_parameters', 'undistorted_image_format',
    'undistorted_image_max_size', 'bundle_outlier_filtering_type', 'align_orientation_prior',
    'triangulation_type', 'retriangulation_ratio', 'use_altitude_tag', 'align_method',
    'bundle_interval', 'bundle_new_points_ratio', 'local_bundle_radius', 'bundle_use_gcp',
    'bundle_use_gps', 'bundle_compensate_gps_bias', 'matching_use_gpu', 'undistort_use_gpu',
]


def get_feature_process_size(max_dims, feature_quality):
    """
    :param max_dims: (width, height) of the largest photo
    :return: size of the largest side of the photos during feature extraction
    """
    feature_quality_scale = {
        'ultra': 1,
        'high': 0.5,
        'medium': 0.25,
        'low': 0.125,
        'lowest': 0.0675,
    }

    w, h = max_dims
    max_dim = max(w, h)

    lower_limit = 320
    upper_limit = 4480
    megapixels = (w * h) / 1e6
    multiplier = 1

    if megapixels < 2:
        multiplier = 2
    elif megapixels > 42:
        multiplier = 0.5

    factor = min(1, feature_quality_scale[feature_quality] * multiplier)
    return min(upper_limit, max(lower_limit, int(max_dim * factor)))


def settings_hash(config):
    settings = {k: v for k, v in config.items() if k not in UNRELATED_SETTINGS}
    with open(os.path.join(context.root_path, "VERSION")) as f:
        settings['odm_version'] = f.read().strip()
    return hashlib.blake2b(json.dumps(settings, sort_keys=True, default=str).encode(), digest_size=8).hexdigest()


def photo_hash(path):
    h = hashlib.blake2b(digest_size=16)
    with open(path, 'rb') as f:
        for block in iter(lambda: f.read(4 * 1024 * 1024), b''):
            h.update(block)
    return h.hexdigest()


def file_state(path):
    s = os.stat(path)
    return s.st_size, s.st_mtime_ns


class EarlyFeatures:
    def __init__(self, project_dir, feature_type, feature_quality, min_num_features, max_concurrency, matcher_type="flann"):
        self.dir = os.path.join(project_dir, EARLY_FEATURES_DIR)
        self.feature_type = feature_type
        self.feature_quality = feature_quality
        self.min_num_features = min_num_features
        self.max_concurrency = max_concurrency
        self.matcher_type = matcher_type
        self.done = {} # path --> state of the file

    def extract(self, paths):
        """
        Extract and save the features of some photos with the same dimensions
        """
        before = {p: file_state(p) for p in paths}
        with ThreadPoolExecutor(self.max_concurrency) as pool:
            hashes = dict(zip(paths, pool.map(photo_hash, paths)))

        w, h = opensfm_io.image_size(paths[0])[::-1]
        work = os.path.join(self.dir, "work")
        shutil.rmtree(work, ignore_errors=True)
        os.makedirs(os.path.join(work, "exif"))

        config = [
            "use_exif_size: no",
            "feature_process_size: %s" % get_feature_process_size((w, h), self.feature_quality),
            "feature_min_frames: %s" % self.min_num_features,
            "processes: %s" % self.max_concurrency,
            "matcher_type: %s" % self.matcher_type.upper(),
            "sift_peak_threshold: 0.066",
            "feature_type: %s" % self.feature_type.upper(),
        ]
        with open(os.path.join(work, "config.yaml"), 'w') as f:
            f.write("\n".join(config))
        with open(os.path.join(work, "image_list.txt"), 'w') as f:
            f.write("\n".join(paths))
        # Panoramas are not used, see use_early_features
        with open(os.path.join(work, "camera_models.json"), 'w') as f:
            f.write(json.dumps({'camera': {'projection_type': 'perspective', 'width': w, 'height': h, 'focal': 0.85, 'k1': 0, 'k2': 0}}))
        for p in paths:
            with open(os.path.join(work, "exif", os.path.basename(p) + ".exif"), 'w') as f:
                f.write(json.dumps({'camera': 'camera', 'width': w, 'height': h}))

        data = DataSet(work)
        features_processing.run_features_processing(data, data.images(), False)

        out_dir = os.path.join(self.dir, settings_hash(data.config))
        os.makedirs(out_dir, exist_ok=True)
        count = 0
        for p in paths:
            name = os.path.basename(p)
            features_file = data._feature_file(name)
            report_file = os.path.join(work, "reports", "features", name + ".json")

            # Skip photos that changed in the meantime
            if os.path.isfile(features_file) and os.path.isfile(report_file) and \
                    os.path.isfile(p) and file_state(p) == before[p]:
                os.replace(report_file, os.path.join(out_dir, hashes[p] + ".json"))
                # Last, because a photo is ready when this file exists
                os.replace(features_file, os.path.join(out_dir, hashes[p] + ".npz"))
                self.done[p] = before[p]
                count += 1
        shutil.rmtree(work, ignore_errors=True)
        return count

    def ready_photos(self, images_dir, seen):
        """
        Photos that did not change since the previous call and have no features yet
        """
        ready = []
        for p in sorted(glob.glob(os.path.join(glob.escape(images_dir), "*"))):
            if os.path.splitext(p)[1].lower() not in context.supported_extensions:
                continue
            try:
                state = file_state(p)
            except OSError:
                continue
            if seen.get(p) == state and state[0] > 0 and self.done.get(p) != state:
                ready.append(p)
            seen[p] = state
        return ready

    def watch(self, images_dir, once=False, interval=2):
        """
        Extract the features of the photos that arrive in a directory, until the stop file exists
        """
        os.makedirs(self.dir, exist_ok=True)
        stop_file = os.path.join(self.dir, STOP_FILE)
        if os.path.isfile(stop_file):
            os.remove(stop_file)

        seen = {}
        failed = {}
        self.ready_photos(images_dir, seen)

        while not os.path.isfile(stop_file):
            if not once:
                time.sleep(interval)
            photos = [p for p in self.ready_photos(images_dir, seen) if failed.get(p) != seen[p]]

            by_size = {}
            for p in photos:
                try:
                    by_size.setdefault(opensfm_io.image_size(p), []).append(p)
                except Exception:
                    # Probably not complete. Tried again if it changes.
                    failed[p] = seen[p]

            if by_size:
                # A few at a time, to stop soon when asked to
                batch = max(by_size.values(), key=len)[:self.max_concurrency * 2]
                try:
                    self.extract(batch)
                except Exception:
                    # One incomplete photo is enough to get here
                    for p in batch:
                        if os.path.isfile(stop_file):
                            break
                        try:
                            self.extract([p])
                        except Exception as e:
                            log.ODM_WARNING("Cannot extract the features of %s early: %s" % (os.path.basename(p), str(e)))
                            failed[p] = seen[p]
                log.ODM_INFO("Extracted the features of %s photos early" % len(self.done))
            elif once:
                break


def use_early_features(opensfm_path):
    """
    Copy the early features that match the photos and settings of an OpenSfM project to it.
    Features of the other photos are extracted by OpenSfM, which skips the ones that exist.
    :return: number of photos with early features
    """
    early_dir = os.path.join(os.path.dirname(os.path.abspath(opensfm_path)), EARLY_FEATURES_DIR)
    if not os.path.isdir(early_dir):
        return 0

    # The photos did all arrive
    with open(os.path.join(early_dir, STOP_FILE), 'w'):
        pass

    data = DataSet(opensfm_path)
    features_dir = os.path.join(early_dir, settings_hash(data.config))
    if not os.path.isdir(features_dir):
        log.ODM_INFO("There are no early features for the settings of this task")
        return 0

    # Masks remove features, and panoramas are processed at another size
    if os.path.isfile(os.path.join(opensfm_path, "mask_list.txt")):
        return 0
    if any(c.is_panorama(c.projection_type) for c in data.load_camera_models().values()):
        return 0

    def copy_features(name):
        h = photo_hash(data._image_file(name))
        source = os.path.join(features_dir, h + ".npz")
        report = os.path.join(features_dir, h + ".json")
        if not os.path.isfile(source) or not os.path.isfile(report):
            return 0
        exif = data.load_exif(name)
        if exif['width'] == 2 * exif['height']:
            return 0

        with open(report) as f:
            r = json.loads(f.read())
        r['image'] = name
        data.save_report(opensfm_io.json_dumps(r), "features/{}.json".format(name))
        data.io_handler.mkdir_p(data._feature_path())
        shutil.copyfile(source, data._feature_file(name) + ".tmp")
        os.replace(data._feature_file(name) + ".tmp", data._feature_file(name))
        return 1

    with ThreadPoolExecutor(max(1, data.config["processes"])) as pool:
        count = sum(pool.map(copy_features, data.images()))
    log.ODM_INFO("Using early features for %s of %s photos" % (count, len(data.images())))
    return count
