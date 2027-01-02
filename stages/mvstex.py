import os, shutil
from functools import partial

from opendm import log
from opendm import io
from opendm import system
from opendm import context
from opendm import types
from opendm import concurrency
from opendm import direct_orthophoto
from opendm.multispectral import get_primary_band_name
from opendm.photo import find_largest_photo_dim
from opendm.objpacker import obj_pack
from opendm.gltf import export_glb
from stages.odm_georeferencing import can_export_early, early_export_path, export_point_cloud

class ODMMvsTexStage(types.ODM_Stage):
    def process(self, args, outputs):
        tree = outputs['tree']
        reconstruction = outputs['reconstruction']

        max_dim = find_largest_photo_dim(reconstruction.photos)
        max_texture_size = 8 * 1024 # default

        if max_dim > 8000:
            log.ODM_INFO("Large input images (%s pixels), increasing maximum texture size." % max_dim)
            max_texture_size *= 3

        draw_directly = direct_orthophoto.is_used(args, tree, reconstruction, outputs)

        class nonloc:
            runs = []

        def add_run(nvm_file, primary=True, band=None):
            subdir = ""
            if not primary and band is not None:
                subdir = band
            
            if not args.skip_3dmodel and (primary or args.use_3dmesh):
                nonloc.runs += [{
                    'out_dir': os.path.join(tree.odm_texturing, subdir),
                    'model': tree.odm_mesh,
                    'nadir': False,
                    'primary': primary,
                    'nvm_file': nvm_file,
                    'labeling_file': os.path.join(tree.odm_texturing, "odm_textured_model_geo_labeling.vec") if subdir else None
                }]

            if not args.use_3dmesh and not draw_directly:
                nonloc.runs += [{
                    'out_dir': os.path.join(tree.odm_25dtexturing, subdir),
                    'model': tree.odm_25dmesh,
                    'nadir': True,
                    'primary': primary,
                    'nvm_file': nvm_file,
                    'labeling_file': os.path.join(tree.odm_25dtexturing, "odm_textured_model_geo_labeling.vec") if subdir else None
                }]

        if reconstruction.multi_camera:

            for band in reconstruction.multi_camera:
                primary = band['name'] == get_primary_band_name(reconstruction.multi_camera, args.primary_band)
                nvm_file = os.path.join(tree.opensfm, "undistorted", "reconstruction_%s.nvm" % band['name'].lower())
                add_run(nvm_file, primary, band['name'].lower())
            
            # Sort to make sure primary band is processed first
            nonloc.runs.sort(key=lambda r: r['primary'], reverse=True)
        else:
            add_run(tree.opensfm_reconstruction_nvm)
        
        # Started at the end of the opensfm stage
        concurrency.wait_for_background_task(outputs, 'opensfm_nvm')

        progress_per_run = 100.0 / max(1, len(nonloc.runs))
        finished = []

        def texture(r):
            if not io.dir_exists(r['out_dir']):
                system.mkdir_p(r['out_dir'])

            odm_textured_model_obj = os.path.join(r['out_dir'], tree.odm_textured_model_obj)
            unaligned_obj = io.related_file_path(odm_textured_model_obj, postfix="_unaligned")
            odm_textured_model_glb = os.path.join(r['out_dir'], tree.odm_textured_model_glb)
            has_glb = args.gltf and r['primary'] and (not r['nadir'] or args.skip_3dmodel)

            def write_glb():
                log.ODM_INFO("Generating glTF Binary")
                try:
                    export_glb(odm_textured_model_obj, odm_textured_model_glb, rtc=reconstruction.get_proj_offset(), _info=log.ODM_INFO)
                except Exception as e:
                    log.ODM_WARNING(str(e))

            if not io.file_exists(odm_textured_model_obj) or self.rerun():
                log.ODM_INFO('Writing MVS Textured file in: %s'
                              % odm_textured_model_obj)

                if os.path.isfile(unaligned_obj):
                    os.unlink(unaligned_obj)

                # Made again below. A missing one tells a resumed run that it was not finished.
                if has_glb and os.path.isfile(odm_textured_model_glb):
                    os.unlink(odm_textured_model_glb)

                # Format arguments to fit Mvs-Texturing app
                skipGlobalSeamLeveling = ""
                keepUnseenFaces = ""
                nadir = ""

                if args.texturing_skip_global_seam_leveling:
                    skipGlobalSeamLeveling = "--skip_global_seam_leveling"
                if args.texturing_keep_unseen_faces:
                    keepUnseenFaces = "--keep_unseen_faces"
                if (r['nadir']):
                    nadir = '--nadir_mode'

                # mvstex definitions
                kwargs = {
                    'bin': context.mvstex_path,
                    'out_dir': os.path.join(r['out_dir'], "odm_textured_model_geo"),
                    'model': r['model'],
                    'dataTerm': 'gmi',
                    'outlierRemovalType': 'gauss_clamping',
                    'skipGlobalSeamLeveling': skipGlobalSeamLeveling,
                    'keepUnseenFaces': keepUnseenFaces,
                    'toneMapping': 'none',
                    'nadirMode': nadir,
                    'numThreads': '--num_threads=%s' % args.max_concurrency,
                    'maxTextureSize': '--max_texture_size=%s' % max_texture_size,
                    'nvm_file': r['nvm_file'],
                    'intermediate': '--no_intermediate_results' if (r['labeling_file'] or not reconstruction.multi_camera) else '',
                    'labelingFile': '-L "%s"' % r['labeling_file'] if r['labeling_file'] else ''
                }

                mvs_tmp_dir = os.path.join(r['out_dir'], 'tmp')

                # mvstex creates a tmp directory, so make sure it is empty
                if io.dir_exists(mvs_tmp_dir):
                    log.ODM_INFO("Removing old tmp directory {}".format(mvs_tmp_dir))
                    shutil.rmtree(mvs_tmp_dir)

                # run texturing binary
                system.run('"{bin}" "{nvm_file}" "{model}" "{out_dir}" '
                        '-d {dataTerm} -o {outlierRemovalType} '
                        '-t {toneMapping} '
                        '{intermediate} '
                        '{skipGlobalSeamLeveling} '
                        '{keepUnseenFaces} '
                        '{nadirMode} '
                        '{labelingFile} '
                        '{numThreads} '
                        '{maxTextureSize} '.format(**kwargs))

                if r['primary'] and (not r['nadir'] or args.skip_3dmodel):
                    # GlTF?
                    if has_glb:
                        if args.texturing_single_material:
                            # The files it reads are replaced below
                            write_glb()
                        else:
                            # Mostly uses a single core, don't make later stages wait for it
                            concurrency.start_background_task(outputs, 'textured_model_glb', write_glb)

                    # Single material?
                    if args.texturing_single_material:
                        log.ODM_INFO("Packing to single material")

                        packed_dir = os.path.join(r['out_dir'], 'packed')
                        if io.dir_exists(packed_dir):
                            log.ODM_INFO("Removing old packed directory {}".format(packed_dir))
                            shutil.rmtree(packed_dir)
                        
                        try:
                            obj_pack(os.path.join(r['out_dir'], tree.odm_textured_model_obj), packed_dir, _info=log.ODM_INFO)
                            
                            # Move packed/* into texturing folder
                            system.delete_files(r['out_dir'], (".vec", ))
                            system.move_files(packed_dir, r['out_dir'])
                            if os.path.isdir(packed_dir):
                                os.rmdir(packed_dir)
                        except Exception as e:
                            log.ODM_WARNING(str(e))


                # Backward compatibility: copy odm_textured_model_geo.mtl to odm_textured_model.mtl
                # for certain older clients which expect a odm_textured_model.mtl
                # to be present for visualization
                # We should remove this at some point in the future
                geo_mtl = os.path.join(r['out_dir'], 'odm_textured_model_geo.mtl')
                if io.file_exists(geo_mtl):
                    nongeo_mtl = os.path.join(r['out_dir'], 'odm_textured_model.mtl')
                    shutil.copy(geo_mtl, nongeo_mtl)

                finished.append(r)
                self.update_progress(progress_per_run * len(finished))
            else:
                log.ODM_WARNING('Found a valid ODM Texture file in: %s'
                                % odm_textured_model_obj)

                # It is written during later stages, so a previous run can have stopped before it was done
                if has_glb and not io.file_exists(odm_textured_model_glb):
                    concurrency.start_background_task(outputs, 'textured_model_glb', write_glb)

        def texture_all():
            # The primary 3D and 2.5D models are independent. Other bands reuse the
            # primary band's labeling files, so they have to wait for them.
            primary_runs = [partial(texture, r) for r in nonloc.runs if r['primary']]
            if args.memory_saver:
                # One at a time, and not while the glTF of the previous model is still being written
                for run in primary_runs:
                    run()
                    concurrency.wait_for_background_task(outputs, 'textured_model_glb')
            else:
                concurrency.run_side_by_side(primary_runs)
            for r in nonloc.runs:
                if not r['primary']:
                    texture(r)

            if draw_directly and args.end_with != 'mvs_texturing' and \
                    (self.rerun() or not io.file_exists(tree.odm_orthophoto_tif)):
                # In place of the textures, so that the export of the point cloud goes on meanwhile
                direct_orthophoto.draw(args, tree, reconstruction, tree.odm_orthophoto_render)
                outputs['orthophoto_drawn'] = True

        if can_export_early(args, tree, reconstruction):
            # The export mostly uses a single core, don't make later stages wait for it
            if not io.dir_exists(tree.odm_georeferencing):
                system.mkdir_p(tree.odm_georeferencing)

            with concurrency.run_in_background(partial(export_point_cloud, args, tree, reconstruction, early_export_path(tree))):
                texture_all()
            outputs['point_cloud_exported'] = True
        else:
            texture_all()

        if args.optimize_disk_space:
            for r in nonloc.runs:
                if io.file_exists(r['model']):
                    os.remove(r['model'])
            
            undistorted_images_path = os.path.join(tree.opensfm, "undistorted", "images")
            if io.dir_exists(undistorted_images_path):
                shutil.rmtree(undistorted_images_path)
