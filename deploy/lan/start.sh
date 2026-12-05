#!/usr/bin/env bash
set -euo pipefail
project=gasn-lan
if (( $# )); then
    [[ $# == 2 && $1 == --test-project && $2 =~ ^gasn-transfer-check-[a-z0-9]+$ ]] || {
        printf '%s\n' 'Usage: start.sh [--test-project gasn-transfer-check-ID]' >&2; exit 1;
    }
    project=$2
fi
cd -- "$(dirname -- "$0")/../.."
[[ -f .env.lan ]] || { printf '%s\n' 'Run load.sh first.' >&2; exit 1; }
[[ -f COMPLETE ]] || { printf '%s\n' 'Incomplete release directory.' >&2; exit 1; }
sha256sum --check SHA256SUMS
python3 deploy/lan/verify_bundle.py --images
chmod 600 .env.lan
# Ignore inherited image overrides; use only the references shipped in this release.
dc() {
    env -u GASN_APP_IMAGE -u GASN_POSTGRES_IMAGE -u GASN_NGINX_IMAGE \
        docker compose --env-file .env.lan --env-file images.env \
        -p "$project" -f compose.lan.yaml "$@"
}
dc config --quiet
# This script is for a FIRST deployment. Stop rather than update an existing project.
[[ -z "$(dc ps -aq)" ]] || { printf '%s\n' 'Existing containers found. Use the documented backup/update procedure.' >&2; exit 1; }
[[ -z "$(docker volume ls -q --filter "label=com.docker.compose.project=$project")" ]] || {
    printf '%s\n' 'Existing project volumes found. Do not initialize over previous data.' >&2; exit 1;
}
dc up -d --no-build --pull never --wait --wait-timeout 240
dc ps -a
printf '%s\n' 'Empty application started. Create accounts and import the approved snapshot before office use.'
