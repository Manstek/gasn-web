#!/usr/bin/env bash
# First installation only; never restores over an existing project.
set -euo pipefail
[[ $# == 1 || $# == 3 ]] || { printf '%s\n' 'Usage: restore_data.sh APP_RELEASE [--test-project gasn-data-check-ID]' >&2; exit 1; }
app=$(cd -- "$1" && pwd)
project=gasn-lan
if [[ $# == 3 ]]; then
    [[ $2 == --test-project && $3 =~ ^gasn-data-check-[a-z0-9]+$ ]] || exit 1
    project=$3
fi
trap 'code=$?; if (( code )); then printf "Restore stopped (project %s). Keep its volumes for inspection; do not retry over existing data.\n" "$project" >&2; fi' EXIT
cd -- "$(dirname -- "$0")"
[[ -f COMPLETE && -f data-manifest.json && -f "$app/.env.lan" ]] || {
    printf '%s\n' 'Incomplete data package or application release not prepared with load.sh.' >&2; exit 1;
}
sha256sum --check SHA256SUMS
python3 check_data_package.py
(cd "$app" && python3 deploy/lan/verify_bundle.py --images)
python3 -c 'import json,sys; from pathlib import Path; d=json.load(open("data-manifest.json")); a=json.load(open(Path(sys.argv[1])/"release.json")); assert d["app_release"]==a["release"], "Application release mismatch"' "$app"
dc() {
    env -u GASN_APP_IMAGE -u GASN_POSTGRES_IMAGE -u GASN_NGINX_IMAGE \
        docker compose --env-file "$app/.env.lan" --env-file "$app/images.env" \
        -p "$project" -f "$app/compose.lan.yaml" "$@"
}
dc config --quiet
[[ -z "$(dc ps -aq)" && -z "$(docker volume ls -q --filter "label=com.docker.compose.project=$project")" ]] || {
    printf '%s\n' 'Existing project containers/volumes found. Refusing restore.' >&2; exit 1;
}
dc up -d --no-build --pull never --wait --wait-timeout 120 db
count=$(dc exec -T db sh -ec 'psql -XAt -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c "SELECT count(*) FROM information_schema.tables WHERE table_schema NOT IN ('"'"'pg_catalog'"'"','"'"'information_schema'"'"');"')
[[ $count == 0 ]] || { printf '%s\n' 'Target database is not empty.' >&2; exit 1; }
dc exec -T db sh -ec 'exec pg_restore --exit-on-error --single-transaction --no-owner --no-acl -U "$POSTGRES_USER" -d "$POSTGRES_DB"' < database.dump
for name in photo_store media import_reports; do
    printf 'Restoring %s...\n' "$name"
    case $name in
        photo_store) target=/data/photo_store ;;
        media) target=/data/media ;;
        import_reports) target=/app/import_reports ;;
    esac
    # One-off app containers use UID 10001; no root helper or additional host bind mounts.
    dc run --rm --no-deps --pull never -T --entrypoint sh init -ec \
        'test -z "$(ls -A "$1")"; exec tar --no-same-owner -xf - -C "$1"' sh "$target" < "$name.tar"
done
dc run --rm --no-deps --pull never -T --entrypoint python init \
    -c "$(cat verify_restored_data.py)" < data-manifest.json
dc up -d --no-build --pull never --wait --wait-timeout 240
dc ps -a
printf '%s\n' 'Restore verified. No users installed: create production accounts before office use.'
