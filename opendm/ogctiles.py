import os
import sys
import shutil
import json
import math
from opendm.utils import double_quote
from opendm import io
from opendm import log
from opendm import system
from opendm.entwine import build_entwine
from opendm.concurrency import has_memory_for, run_side_by_side, start_background_task, wait_for_background_task
import fiona
from shapely.geometry import shape

def build_textured_model(input_obj, output_path, reference_lla = None, model_bounds_file=None):
    if not os.path.isfile(input_obj):
        log.ODM_WARNING("No input OBJ file to process")
        return

    log.ODM_INFO("Generating OGC 3D Tiles textured model")
    lat = lon = alt = 0
    
    # Read reference_lla.json (if provided)
    if reference_lla is not None and os.path.isfile(reference_lla):
        try:
            with open(reference_lla) as f:
                reference_lla = json.loads(f.read())
                lat = reference_lla['latitude']
                lon = reference_lla['longitude']
                alt = reference_lla['altitude']
        except Exception as e:
            log.ODM_WARNING("Cannot read %s: %s" % (reference_lla, str(e)))

    # Read model bounds (if provided)
    divisions = 1 # default
    DIV_THRESHOLD = 10000 # m^2 (this is somewhat arbitrary)

    if model_bounds_file is not None and os.path.isfile(model_bounds_file):
        try:
            with fiona.open(model_bounds_file, 'r') as f:
                if len(f) == 1:
                    poly = shape(f[1]['geometry'])
                    area = poly.area
                    log.ODM_INFO("Approximate area: %s m^2" % round(area, 2))

                    if area < DIV_THRESHOLD:
                        divisions = 0
                    else:
                        divisions = math.ceil(math.log((area / DIV_THRESHOLD), 4))
                else:
                    log.ODM_WARNING("Invalid boundary file: %s" % model_bounds_file)
        except Exception as e:
            log.ODM_WARNING("Cannot read %s: %s" % (model_bounds_file, str(e)))

    try:
        kwargs = {
            'input': input_obj,
            'output': output_path,
            'divisions': divisions,
            'lat': lat,
            'lon': lon,
            'alt': alt,
        }
        system.run('Obj2Tiles "{input}" "{output}" --divisions {divisions} --lat {lat} --lon {lon} --alt {alt} '.format(**kwargs))
        return True

    except Exception as e:
        log.ODM_WARNING("Cannot build 3D tiles textured model: %s" % str(e))

def build_pointcloud(input_pointcloud, output_path, max_concurrency):
    if not os.path.isfile(input_pointcloud):
        log.ODM_WARNING("No input point cloud file to process")
        return

    log.ODM_INFO("Generating OGC 3D Tiles point cloud")
    
    try:
        if not os.path.isdir(output_path):
            os.mkdir(output_path)

        tmpdir = os.path.join(output_path, "tmp")
        entwine_output = os.path.join(output_path, "entwine")
        
        build_entwine([input_pointcloud], tmpdir, entwine_output, max_concurrency, "EPSG:4978")
        
        kwargs = {
            'input': entwine_output,
            'output': output_path,
            'threads': max_concurrency,
        }
        system.run('entwine convert --threads {threads} -i "{input}" -o "{output}"'.format(**kwargs))

        for d in [tmpdir, entwine_output]:
            if os.path.isdir(d):
                shutil.rmtree(d)
        return True
    except Exception as e:
        log.ODM_WARNING("Cannot build 3D tiles point cloud: %s" % str(e))


def build_in_place(build, output_path, rerun):
    """
    Build a directory of tiles under a temporary name, so that one with
    the final name is always complete
    """
    if os.path.isdir(output_path):
        if not rerun:
            log.ODM_WARNING("OGC 3D Tiles %s already generated" % output_path)
            return
        shutil.rmtree(output_path)

    partial_path = output_path + ".partial"
    if os.path.isdir(partial_path):
        shutil.rmtree(partial_path)
    os.makedirs(os.path.dirname(output_path), exist_ok=True)

    if build(partial_path):
        os.rename(partial_path, output_path)
    elif os.path.isdir(partial_path):
        shutil.rmtree(partial_path)


def build_model_tiles(tree, rerun=False):
    reference_lla = os.path.join(tree.opensfm, "reference_lla.json")
    model_bounds_file = os.path.join(tree.odm_georeferencing, 'odm_georeferenced_model.bounds.gpkg')

    input_obj = os.path.join(tree.odm_texturing, tree.odm_textured_model_obj)
    if not os.path.isfile(input_obj):
        input_obj = os.path.join(tree.odm_25dtexturing, tree.odm_textured_model_obj)

    build_in_place(lambda path: build_textured_model(input_obj, path, reference_lla, model_bounds_file),
                   os.path.join(tree.ogc_tiles, "model"), rerun)


def build_point_cloud_tiles(args, tree, rerun=False):
    build_in_place(lambda path: build_pointcloud(tree.odm_georeferencing_model_laz, path, args.max_concurrency),
                   os.path.join(tree.ogc_tiles, "pointcloud"), rerun)


def can_start_early(args, tree):
    """
    Can the tiles be created while the stages before the last one are processed?
    """
    return (getattr(args, '3d_tiles') and args.rerun is None and args.end_with == 'odm_postprocess'
        and has_memory_for(tree.odm_georeferencing_model_laz, 3))


def rerun_3dtiles(args):
    return args.rerun_all or (args.rerun_from is not None and 'odm_postprocess' in args.rerun_from)


def start_model_tiles(args, tree, outputs):
    """
    Once the textured models are final
    """
    if can_start_early(args, tree):
        outputs['3d_tiles_model_started'] = True
        start_background_task(outputs, '3d_tiles_model', lambda: build_model_tiles(tree, rerun_3dtiles(args)))


def start_point_cloud_tiles(args, tree, outputs):
    """
    Once the point cloud is final
    """
    if can_start_early(args, tree):
        outputs['3d_tiles_pointcloud_started'] = True
        start_background_task(outputs, '3d_tiles_pointcloud', lambda: build_point_cloud_tiles(args, tree, rerun_3dtiles(args)))


def build_3dtiles(args, tree, outputs, rerun=False):
    tasks = []
    if not outputs.pop('3d_tiles_model_started', False):
        tasks.append(lambda: build_model_tiles(tree, rerun))
    if not outputs.pop('3d_tiles_pointcloud_started', False):
        tasks.append(lambda: build_point_cloud_tiles(args, tree, rerun))

    if has_memory_for(tree.odm_georeferencing_model_laz, 2):
        run_side_by_side(tasks)
    else:
        for task in tasks:
            task()

    wait_for_background_task(outputs, '3d_tiles_model')
    wait_for_background_task(outputs, '3d_tiles_pointcloud')
