#!/bin/sh
# Cold, fenced backup. Leaves the source stopped with restart disabled.
set -eu
umask 077
compose_file=${1:-compose.yaml}
backup_dir=${2:?Usage: sh deploy/proxmox/backup.sh COMPOSE_FILE NEW_BACKUP_DIRECTORY}
[ ! -e "$backup_dir" ] || { echo 'Choose a new backup directory.' >&2; exit 1; }
cid=$(docker compose --env-file .env -f "$compose_file" ps -aq classcheck)
[ -n "$cid" ] || { echo 'Existing app container not found.' >&2; exit 1; }
image=$(docker inspect -f '{{.Image}}' "$cid")
mkdir -m 700 "$backup_dir"
docker update --restart=no "$cid" >/dev/null
docker compose --env-file .env -f "$compose_file" stop -t 45 classcheck
[ "$(docker inspect -f '{{.State.Running}}' "$cid")" = false ]
docker run --rm --network none --user 0 --volumes-from "$cid":ro --entrypoint tar "$image" -C /data -czf - . > "$backup_dir/data.tar.gz"
cp .env "$backup_dir/env.private"
cp "$compose_file" "$backup_dir/compose.reference.yaml"
chmod 600 "$backup_dir"/*
(cd "$backup_dir" && sha256sum data.tar.gz env.private > SHA256SUMS)
echo 'Backup complete. Source remains stopped, restart policy=no. Do not start both copies.'
