from opendm import context
from opendm.system import run
from opendm import log
from opendm.point_cloud import export_summary_json
from osgeo import gdal, ogr
import numpy as np
import json, math, os
from opendm.concurrency import get_max_memory
from opendm.utils import double_quote

def crop_on_same_grid(gpkg_path, input_file, output_file, gdal_options, strip_rows=2048):
    """
    Crop a raster with an alpha band by copying its pixels. Gives the same result as
    gdalwarp -crop_to_cutline -dstalpha, which spends most of its time on a single core
    to resample pixels that do not move.
    :return False, without writing anything, if the raster has to be warped instead
    """
    source = gdal.OpenEx(input_file, gdal.OF_RASTER, open_options=['NUM_THREADS=%s' % gdal_options.get('NUM_THREADS', 'ALL_CPUS')])
    cutline = ogr.Open(gpkg_path)
    if source is None or cutline is None or cutline.GetLayerCount() != 1:
        return False
    layer = cutline.GetLayer(0)
    srs, layer_srs = source.GetSpatialRef(), layer.GetSpatialRef()
    x0, dx, rx, y0, ry, dy = source.GetGeoTransform()
    count = source.RasterCount
    dtype = source.GetRasterBand(1).DataType
    opaque = {gdal.GDT_Byte: 255, gdal.GDT_UInt16: 65535}.get(dtype)
    if (srs is None or layer_srs is None or not srs.IsSame(layer_srs) or
            rx != 0 or ry != 0 or dx <= 0 or dy >= 0 or
            count < 2 or opaque is None or layer.GetFeatureCount() == 0 or
            source.GetRasterBand(count).GetColorInterpretation() != gdal.GCI_AlphaBand or
            any(source.GetRasterBand(b).GetColorInterpretation() == gdal.GCI_AlphaBand for b in range(1, count)) or
            any(source.GetRasterBand(b).DataType != dtype or source.GetRasterBand(b).GetNoDataValue() is not None
                for b in range(1, count + 1))):
        return False

    # Pixels that are entirely within the extent of the cutline
    min_x, max_x, min_y, max_y = layer.GetExtent()
    eps = 1e-5
    left, right = math.ceil((min_x - x0) / dx - eps), math.floor((max_x - x0) / dx + eps)
    top, bottom = math.ceil((max_y - y0) / dy - eps), math.floor((min_y - y0) / dy + eps)
    if left < 0 or top < 0 or right > source.RasterXSize or bottom > source.RasterYSize or left >= right or top >= bottom:
        return False
    width, height = right - left, bottom - top

    output = gdal.GetDriverByName('GTiff').Create(output_file, width, height, count, dtype,
                                                  options=['%s=%s' % o for o in gdal_options.items()] +
                                                          (['PHOTOMETRIC=RGB', 'ALPHA=YES'] if count == 4 else []))
    output.SetSpatialRef(srs)
    output.SetGeoTransform((x0 + left * dx, dx, 0, y0 + top * dy, 0, dy))
    output.SetMetadata(source.GetMetadata())
    for b in range(1, count + 1):
        band = source.GetRasterBand(b)
        output.GetRasterBand(b).SetColorInterpretation(band.GetColorInterpretation())
        if band.GetDescription():
            output.GetRasterBand(b).SetDescription(band.GetDescription())

    for row in range(0, height, strip_rows):
        rows = min(strip_rows, height - row)
        pixels = source.ReadAsArray(left, top + row, width, rows, interleave='pixel')

        inside = gdal.GetDriverByName('MEM').Create('', width, rows, 1, gdal.GDT_Byte)
        inside.SetSpatialRef(srs)
        inside.SetGeoTransform((x0 + left * dx, dx, 0, y0 + (top + row) * dy, 0, dy))
        gdal.RasterizeLayer(inside, [1], layer, burn_values=[1])

        alpha = pixels[:, :, -1]
        visible = alpha == opaque
        if not np.array_equal(visible, alpha != 0):
            raise ValueError('some pixels are partly transparent')
        pixels *= (visible & (inside.ReadAsArray() != 0))[:, :, None]
        output.WriteArray(pixels, 0, row, interleave='pixel')

    output.FlushCache()
    return True


class Cropper:
    def __init__(self, storage_dir, files_prefix = "crop"):
        self.storage_dir = storage_dir
        self.files_prefix = files_prefix

    def path(self, suffix):
        """
        @return a path relative to storage_dir and prefixed with files_prefix
        """
        return os.path.join(self.storage_dir, '{}.{}'.format(self.files_prefix, suffix))

    @staticmethod
    def crop(gpkg_path, geotiff_path, gdal_options, keep_original=True, warp_options=[]):
        if not os.path.exists(gpkg_path) or not os.path.exists(geotiff_path):
            log.ODM_WARNING("Either {} or {} does not exist, will skip cropping.".format(gpkg_path, geotiff_path))
            return geotiff_path

        log.ODM_INFO("Cropping %s" % geotiff_path)

        # Rename original file
        # path/to/odm_orthophoto.tif --> path/to/odm_orthophoto.original.tif
        
        path, filename = os.path.split(geotiff_path)
        # path = path/to
        # filename = odm_orthophoto.tif

        basename, ext = os.path.splitext(filename)
        # basename = odm_orthophoto
        # ext = .tif

        original_geotiff = os.path.join(path, "{}.original{}".format(basename, ext))
        os.replace(geotiff_path, original_geotiff)

        try:
            # Same result as below, but faster
            if warp_options == ['-dstalpha'] and crop_on_same_grid(gpkg_path, original_geotiff, geotiff_path, gdal_options):
                if not keep_original:
                    os.remove(original_geotiff)
                return geotiff_path
        except Exception as e:
            log.ODM_WARNING('Cannot copy the pixels to crop, will use gdalwarp: {}'.format(e))

        # Otherwise gdalwarp would add to it
        if os.path.exists(geotiff_path):
            os.remove(geotiff_path)

        try:
            kwargs = {
                'gpkg_path': double_quote(gpkg_path),
                'geotiffInput': double_quote(original_geotiff),
                'geotiffOutput': double_quote(geotiff_path),
                'options': ' '.join(map(lambda k: '-co {}={}'.format(k, gdal_options[k]), gdal_options)),
                'warpOptions': ' '.join(warp_options),
                'max_memory': get_max_memory(),
                'threads': gdal_options.get('NUM_THREADS', 'ALL_CPUS')
            }

            run('gdalwarp -cutline {gpkg_path} '
                '-multi -wo NUM_THREADS={threads} '
                '-crop_to_cutline '
                '{options} '
                '{warpOptions} '
                '{geotiffInput} '
                '{geotiffOutput} '
                '--config GDAL_CACHEMAX {max_memory}%'.format(**kwargs))

            if not keep_original:
                os.remove(original_geotiff)

        except Exception as e:
            log.ODM_WARNING('Something went wrong while cropping: {}'.format(e))
            
            # Revert rename
            os.replace(original_geotiff, geotiff_path)

        return geotiff_path

    @staticmethod
    def merge_bounds(input_bound_files, output_bounds, buffer_distance = 0):
        """
        Merge multiple bound files into a single bound computed from the convex hull
        of all bounds (minus a buffer distance in meters)
        """
        geomcol = ogr.Geometry(ogr.wkbGeometryCollection)

        driver = ogr.GetDriverByName('GPKG')
        srs = None

        for input_bound_file in input_bound_files:
            ds = driver.Open(input_bound_file, 0) # ready-only

            layer = ds.GetLayer()
            srs = layer.GetSpatialRef()

            # Collect all Geometry
            for feature in layer:
                geomcol.AddGeometry(feature.GetGeometryRef())
            
            ds = None

        # Calculate convex hull
        convexhull = geomcol.ConvexHull()

        # If buffer distance is specified
        # Create two buffers, one shrunk by
        # N + 3 and then that buffer expanded by 3
        # so that we get smooth corners. \m/
        BUFFER_SMOOTH_DISTANCE = 3

        if buffer_distance > 0:
            convexhull = convexhull.Buffer(-(buffer_distance + BUFFER_SMOOTH_DISTANCE))
            convexhull = convexhull.Buffer(BUFFER_SMOOTH_DISTANCE)

        # Save to a new file
        if os.path.exists(output_bounds):
            driver.DeleteDataSource(output_bounds)

        out_ds = driver.CreateDataSource(output_bounds)
        layer = out_ds.CreateLayer("convexhull", srs=srs, geom_type=ogr.wkbPolygon)

        feature_def = layer.GetLayerDefn()
        feature = ogr.Feature(feature_def)
        feature.SetGeometry(convexhull)
        layer.CreateFeature(feature)
        feature = None

        # Save and close output data source
        out_ds = None

    def create_bounds_geojson(self, pointcloud_path, buffer_distance = 0, decimation_step=40):
        """
        Compute a buffered polygon around the data extents (not just a bounding box)
        of the given point cloud.

        @return filename to GeoJSON containing the polygon
        """
        if not os.path.exists(pointcloud_path):
            log.ODM_WARNING('Point cloud does not exist, cannot generate bounds {}'.format(pointcloud_path))
            return ''

        # Do decimation prior to extracting boundary information
        decimated_pointcloud_path = self.path('decimated.las')

        run("pdal translate -i \"{}\" "
            "-o \"{}\" "
            "decimation "
            "--filters.decimation.step={} ".format(pointcloud_path, decimated_pointcloud_path, decimation_step))

        if not os.path.exists(decimated_pointcloud_path):
            log.ODM_WARNING('Could not decimate point cloud, thus cannot generate GPKG bounds {}'.format(decimated_pointcloud_path))
            return ''

        # Use PDAL to dump boundary information
        # then read the information back

        boundary_file_path = self.path('boundary.json')

        run('pdal info --boundary --filters.hexbin.edge_length=1 --filters.hexbin.threshold=1 "{0}" > "{1}"'.format(decimated_pointcloud_path,  boundary_file_path))
        
        pc_geojson_boundary_feature = None

        with open(boundary_file_path, 'r') as f:
            json_f = json.loads(f.read())
            pc_geojson_boundary_feature = json_f['boundary']['boundary_json']

        if pc_geojson_boundary_feature is None: raise RuntimeError("Could not determine point cloud boundaries")

        # Write bounds to GeoJSON
        tmp_bounds_geojson_path = self.path('tmp-bounds.geojson')
        with open(tmp_bounds_geojson_path, "w") as f:
            f.write(json.dumps({
                "type": "FeatureCollection",
                "features": [{
                    "type": "Feature",
                    "geometry": pc_geojson_boundary_feature
                }]
            }))

        # Create a convex hull around the boundary
        # as to encompass the entire area (no holes)    
        driver = ogr.GetDriverByName('GeoJSON')
        ds = driver.Open(tmp_bounds_geojson_path, 0) # ready-only
        layer = ds.GetLayer()

        # Collect all Geometry
        geomcol = ogr.Geometry(ogr.wkbGeometryCollection)
        for feature in layer:
            geomcol.AddGeometry(feature.GetGeometryRef())

        # Calculate convex hull
        convexhull = geomcol.ConvexHull()

        # If buffer distance is specified
        # Create two buffers, one shrunk by
        # N + 3 and then that buffer expanded by 3
        # so that we get smooth corners. \m/
        BUFFER_SMOOTH_DISTANCE = 3

        if buffer_distance > 0:
            # For small areas, check that buffering doesn't obliterate 
            # our hull
            tmp = convexhull.Buffer(-(buffer_distance + BUFFER_SMOOTH_DISTANCE))
            tmp = tmp.Buffer(BUFFER_SMOOTH_DISTANCE)
            if tmp.Area() > 0:
                convexhull = tmp
            else:
                log.ODM_WARNING("Very small crop area detected, we will not smooth it.")

        # Save to a new file
        bounds_geojson_path = self.path('bounds.geojson')
        if os.path.exists(bounds_geojson_path):
            os.remove(bounds_geojson_path)

        out_ds = driver.CreateDataSource(bounds_geojson_path)
        layer = out_ds.CreateLayer("convexhull", geom_type=ogr.wkbPolygon)

        feature_def = layer.GetLayerDefn()
        feature = ogr.Feature(feature_def)
        feature.SetGeometry(convexhull)
        layer.CreateFeature(feature)
        feature = None

        # Save and close data sources
        out_ds = ds = None

        # Remove decimated point cloud
        if os.path.exists(decimated_pointcloud_path):
            os.remove(decimated_pointcloud_path)
        
        # Remove tmp bounds
        if os.path.exists(tmp_bounds_geojson_path):
            os.remove(tmp_bounds_geojson_path)

        return bounds_geojson_path


    def create_bounds_gpkg(self, pointcloud_path, buffer_distance = 0, decimation_step=40):
        """
        Compute a buffered polygon around the data extents (not just a bounding box)
        of the given point cloud.
        
        @return filename to Geopackage containing the polygon
        """
        if not os.path.exists(pointcloud_path):
            log.ODM_WARNING('Point cloud does not exist, cannot generate GPKG bounds {}'.format(pointcloud_path))
            return ''

        bounds_geojson_path = self.create_bounds_geojson(pointcloud_path, buffer_distance, decimation_step)

        summary_file_path = os.path.join(self.storage_dir, '{}.summary.json'.format(self.files_prefix))
        export_summary_json(pointcloud_path, summary_file_path)
        
        pc_proj4 = None
        with open(summary_file_path, 'r') as f:
            json_f = json.loads(f.read())
            pc_proj4 = json_f['summary']['srs']['proj4']

        if pc_proj4 is None: raise RuntimeError("Could not determine point cloud proj4 declaration")

        bounds_gpkg_path = os.path.join(self.storage_dir, '{}.bounds.gpkg'.format(self.files_prefix))

        if os.path.isfile(bounds_gpkg_path):
            os.remove(bounds_gpkg_path)

        # Convert bounds to GPKG
        kwargs = {
            'input': double_quote(bounds_geojson_path),
            'output': double_quote(bounds_gpkg_path),
            'proj4': pc_proj4
        }

        run('ogr2ogr -overwrite -f GPKG -a_srs "{proj4}" {output} {input}'.format(**kwargs))

        return bounds_gpkg_path

