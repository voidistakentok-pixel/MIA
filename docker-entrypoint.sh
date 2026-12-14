#!/bin/sh
# Runs the container command. Render mounts persistent disks owned by root, so the container starts
# as root only to give the mia user ownership of the data directories, then drops to that user.
# MIA_RUN_MIGRATIONS=true applies migrations before the command (used where pre-deploy hooks are unavailable).
set -eu
if [ "$(id -u)" = "0" ]; then
  for dir in "$MIA_DATA_DIR" "$MIA_DATA_DIR/raw" "$MIA_DATA_DIR/research" "$MIA_DATA_DIR/research/autonomous"; do
    mkdir -p "$dir"
    chown mia:mia "$dir"
  done
  exec setpriv --reuid=10001 --regid=10001 --clear-groups sh /app/docker-entrypoint.sh "$@"
fi
if [ "${MIA_RUN_MIGRATIONS:-false}" = "true" ]; then
  alembic upgrade head
fi
exec "$@"
