import os, math
from functools import partial

from opendm import log
from opendm import io
from opendm import system
from opendm import context
from opendm import mesh
from opendm import gsd
from opendm import concurrency
from opendm import direct_orthophoto
from opendm import types
from opendm.dem import commands

class ODMeshingStage(types.ODM_Stage):
    def process(self, args, outputs):
        tree = outputs['tree']
        reconstruction = outputs['reconstruction']

        # define paths and create working directories
        system.mkdir_p(tree.odm_meshing)

        depth = self.params.get('oct_tree')
        if args.memory_saver and depth > 11:
            # Each level deeper takes several times the memory
            log.ODM_WARNING('Memory saver: using mesh octree depth 11 instead of %s' % depth)
            depth = 11

        # The 3D and 2.5D meshes only read the point cloud, so they are built side by side
        tasks = []

        def mesh_3d():
          if not io.file_exists(tree.odm_mesh) or self.rerun():
              log.ODM_INFO('Writing ODM Mesh file in: %s' % tree.odm_mesh)

              mesh.screened_poisson_reconstruction(tree.filtered_point_cloud,
                tree.odm_mesh,
                depth=depth,
                samples=self.params.get('samples'),
                maxVertexCount=self.params.get('max_vertex'),
                pointWeight=self.params.get('point_weight'),
                threads=max(1, self.params.get('max_concurrency') - 1)), # poissonrecon can get stuck on some machines if --threads == all cores
          else:
              log.ODM_WARNING('Found a valid ODM Mesh file in: %s' %
                              tree.odm_mesh)

        def mesh_25d():
          if not io.file_exists(tree.odm_25dmesh) or self.rerun():

              log.ODM_INFO('Writing ODM 2.5D Mesh file in: %s' % tree.odm_25dmesh)

              multiplier = math.pi / 2.0
              radius_steps = commands.get_dem_radius_steps(tree.filtered_point_cloud_stats, 3, args.orthophoto_resolution, multiplier=multiplier)
              dsm_resolution = radius_steps[0] / multiplier

              log.ODM_INFO('ODM 2.5D DSM resolution: %s' % dsm_resolution)
              
              if args.fast_orthophoto:
                  dsm_resolution *= 8.0

              mesh.create_25dmesh(tree.filtered_point_cloud, tree.odm_25dmesh,
                    radius_steps,
                    dsm_resolution=dsm_resolution, 
                    depth=depth,
                    maxVertexCount=self.params.get('max_vertex'),
                    samples=self.params.get('samples'),
                    available_cores=args.max_concurrency,
                    method='poisson' if args.fast_orthophoto else 'gridded',
                    smooth_dsm=True,
                    max_tiles=None if reconstruction.has_geotagged_photos() else math.ceil(len(reconstruction.photos) / 2))
          else:
              log.ODM_WARNING('Found a valid ODM 2.5D Mesh file in: %s' %
                              tree.odm_25dmesh)

        # Create full 3D model unless --skip-3dmodel is set
        if not args.skip_3dmodel:
            tasks.append(mesh_3d)

        # Always generate a 2.5D mesh
        # unless --use-3dmesh is set, or it's not needed for the orthophoto.
        if direct_orthophoto.is_used(args, tree, reconstruction, outputs):
            if not io.file_exists(direct_orthophoto.surface_path(tree)) or self.rerun():
                tasks.append(partial(direct_orthophoto.create_surface, args, tree, reconstruction))
        elif not args.use_3dmesh:
            tasks.append(mesh_25d)

        def run_all():
            if args.memory_saver:
                # Not side by side: each mesh needs most of the memory
                for task in tasks:
                    task()
            else:
                concurrency.run_side_by_side(tasks)

        try:
            run_all()
        except system.SubprocessException:
            # A mesh that failed side by side has already been tried again on its own
            if args.skip_3dmodel or depth <= 11:
                raise
            log.ODM_WARNING('Could not build the mesh, will retry with mesh octree depth 11 instead of %s' % depth)
            depth = 11
            run_all()
