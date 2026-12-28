#!/usr/bin/env python3
"""Find the features of photos while they are still being uploaded.

Start this when an upload starts, with the same options as the task:

    python scripts/early_features.py --project-path /datasets project --feature-quality high

It processes photos as they arrive in the images folder of the project (or --images) and
stops when the task starts, or with --once when there are no photos left. The task uses the
features of each photo that is still the same, if its options did not change either.
"""
import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def main():
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--images")
    parser.add_argument("--once", action="store_true")
    own, odm_args = parser.parse_known_args()

    from opendm import config, log
    from opendm.gpu import has_gpu, has_popsift_and_can_handle_texsize
    from opendm.early_features import EarlyFeatures

    args = config.config(odm_args)
    project_dir = os.path.join(args.project_path, args.name)

    if args.matcher_type == "bow":
        log.ODM_WARNING("Not available with BOW matching")
        return
    if args.feature_type == "sift" and has_gpu(args) and has_popsift_and_can_handle_texsize(1, 1):
        log.ODM_WARNING("Not available when features are extracted with the GPU")
        return
    if hasattr(os, "nice"):
        # Running tasks go first
        os.nice(10)

    os.makedirs(project_dir, exist_ok=True)
    EarlyFeatures(project_dir, args.feature_type, args.feature_quality,
                  args.min_num_features, args.max_concurrency, args.matcher_type).watch(
                      own.images or os.path.join(project_dir, "images"), own.once)


if __name__ == "__main__":
    main()
