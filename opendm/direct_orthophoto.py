"""
Orthophotos drawn straight from a surface model and the original photos,
without making a mesh and textures first (--orthophoto-direct)
"""
import math
import os
import shutil

import numpy as np

from opendm import context
from opendm import gsd
from opendm import io
from opendm import log
from opendm import reconstruction_json
from opendm import system
from opendm.dem import commands
from opendm.utils import double_quote, get_depthmap_resolution

# Only save the camera mappings for some of the pixels. They are smooth: interpolating
# in between is off by much less than a hundredth of a pixel.
MAPPING_STEP = 8


def unsupported_reason(args, tree, reconstruction):
    """
    Why can't the orthophoto of this dataset be drawn without a mesh? None if it can
    """
    if args.use_3dmesh:
        return "--use-3dmesh is set"
    if args.fast_orthophoto:
        return "--fast-orthophoto is set"
    if args.skip_orthophoto:
        return "--skip-orthophoto is set"
    if args.radiometric_calibration != "none":
        return "--radiometric-calibration is set"
    if reconstruction.multi_camera:
        return "the photos have multiple bands"
    if not reconstruction.is_georeferenced():
        return "the photos are not georeferenced"
    if tree.odm_align_file is not None:
        return "the point cloud will be aligned to another one"
    if any(p.is_thermal() for p in reconstruction.photos):
        return "the photos are thermal"
    if any(os.path.splitext(p.filename)[1].lower() not in ['.jpg', '.jpeg'] for p in reconstruction.photos):
        return "some photos are not JPEG files"
    if any(p.camera_projection in ['spherical', 'equirectangular', 'dual'] for p in reconstruction.photos) or \
            args.camera_lens in ['spherical', 'equirectangular', 'dual']:
        return "some photos are panoramas"
    return None


def is_used(args, tree, reconstruction, outputs):
    """
    Should this run draw the orthophoto without a mesh?
    """
    if not args.orthophoto_direct:
        return False

    if 'orthophoto_direct' not in outputs:
        reason = unsupported_reason(args, tree, reconstruction)
        if reason is not None:
            log.ODM_WARNING("Cannot use --orthophoto-direct, %s. The orthophoto will be made from a mesh instead." % reason)
        outputs['orthophoto_direct'] = reason is None

    return outputs['orthophoto_direct']


def get_mvs_image_size(args, photos, image_max_size):
    """
    Size of the images that OpenMVS ends up using, which it otherwise
    makes itself from the larger ones (see stages/openmvs.py)
    """
    size = get_depthmap_resolution(args, photos)
    if image_max_size <= size:
        return image_max_size
    level = int(round(math.log(image_max_size / float(size)) / math.log(2)))
    min_size = 320 if args.pc_quality in ["low", "lowest"] else 640
    return min(image_max_size, max(min_size, int(image_max_size) >> level))


def surface_path(tree):
    return os.path.join(tree.odm_meshing, "orthophoto_surface.tif")


def create_surface(args, tree, reconstruction):
    """
    The same surface model that the 2.5D mesh is made from
    """
    tmp_dir = os.path.join(tree.odm_meshing, "tmp_surface")
    if os.path.isdir(tmp_dir):
        shutil.rmtree(tmp_dir)
    os.mkdir(tmp_dir)

    multiplier = math.pi / 2.0
    radius_steps = commands.get_dem_radius_steps(tree.filtered_point_cloud_stats, 3, args.orthophoto_resolution, multiplier=multiplier)
    commands.create_dem(tree.filtered_point_cloud, 'surface', output_type='max', radiuses=radius_steps, gapfill=True,
                        outdir=tmp_dir, resolution=radius_steps[0] / multiplier, max_workers=args.max_concurrency,
                        apply_smoothing=True)
    os.replace(os.path.join(tmp_dir, 'surface.tif'), surface_path(tree))
    shutil.rmtree(tmp_dir)


def save_views(tree, views_dir):
    """
    Write the cameras in the format of the direct_orthophoto program
    """
    from opensfm import io as opensfm_io
    from opensfm import pygeometry, undistort

    reconstruction = reconstruction_json.load(tree.opensfm_reconstruction)[0]
    reconstruction = opensfm_io.reconstruction_from_json({**reconstruction, 'points': {}})

    # The undistorted cameras and their mapping are the same ones used for textures
    cameras = {}
    for i, (camera_id, camera) in enumerate(reconstruction.cameras.items()):
        undistorted = getattr(undistort, 'perspective_camera_from_%s' % camera.projection_type)(camera)
        x, y = pygeometry.compute_camera_mapping(camera, undistorted, camera.width, camera.height)
        cols = np.append(np.arange(0, camera.width - 1, MAPPING_STEP), camera.width - 1)
        rows = np.append(np.arange(0, camera.height - 1, MAPPING_STEP), camera.height - 1)
        name = 'mapping_%d.bin' % i
        with open(os.path.join(views_dir, name), 'wb') as f:
            np.array([len(cols), len(rows), MAPPING_STEP], dtype='<i4').tofile(f)
            for m in (x, y):
                m[np.ix_(rows, cols)].astype('<f4').tofile(f)
        cameras[camera_id] = (undistorted.focal * max(camera.width, camera.height), name)

    views_file = os.path.join(views_dir, 'views.txt')
    with open(views_file, 'w', encoding='utf-8') as f:
        for shot_id in sorted(reconstruction.shots):
            shot = reconstruction.shots[shot_id]
            focal, mapping = cameras[shot.camera.id]
            numbers = [focal] + list(shot.pose.get_rotation_matrix().ravel()) + list(shot.pose.translation)
            f.write('%d %d %s %s %s\n' % (shot.camera.width, shot.camera.height, ' '.join(repr(float(n)) for n in numbers),
                                          mapping, os.path.join(tree.dataset_raw, shot_id)))
    return views_file


def draw(args, tree, reconstruction, output_file):
    """
    Draw the orthophoto, not cropped yet
    """
    from opendm.orthophoto import get_orthophoto_vars

    if not io.file_exists(surface_path(tree)):
        create_surface(args, tree, reconstruction)

    resolution = gsd.cap_resolution(args.orthophoto_resolution, tree.opensfm_reconstruction,
                                    ignore_gsd=args.ignore_gsd,
                                    ignore_resolution=args.best_resolution,
                                    has_gcp=reconstruction.has_gcp())

    system.mkdir_p(tree.odm_orthophoto)
    views_dir = os.path.join(tree.odm_orthophoto, "tmp_views")
    if os.path.isdir(views_dir):
        shutil.rmtree(views_dir)
    os.mkdir(views_dir)

    variables = get_orthophoto_vars(args)
    system.run(' '.join([
        double_quote(context.direct_orthophoto_path),
        '-views', double_quote(save_views(tree, views_dir)),
        '-dsm', double_quote(surface_path(tree)),
        '-outputFile', double_quote(output_file),
        '-outputCornerFile', double_quote(tree.odm_orthophoto_corners),
        '-resolution', str(1.0 / (resolution / 100.0)),
        '-agreement', str(args.orthophoto_direct_agreement),
        '-wholeObjects', str(int(args.orthophoto_direct_whole_objects)),
        '-utm_east_offset', str(reconstruction.georef.utm_east_offset),
        '-utm_north_offset', str(reconstruction.georef.utm_north_offset),
        '-a_srs', '"%s"' % reconstruction.georef.proj4(),
        '-threads', str(args.max_concurrency)
    ] + ['-co %s=%s' % (k, variables[k]) for k in variables]))
    shutil.rmtree(views_dir)
