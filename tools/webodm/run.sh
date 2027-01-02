#!/bin/bash
# NodeODM starts ODM through this file
exec /code/scripts/docker-entrypoint.sh python3 /code/run.py "$@"
