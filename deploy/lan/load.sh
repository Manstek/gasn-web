#!/usr/bin/env bash
set -euo pipefail
cd -- "$(dirname -- "$0")/../.."
[[ -f COMPLETE ]] || { printf '%s\n' 'Incomplete release directory.' >&2; exit 1; }
command -v python3 >/dev/null
sha256sum --check SHA256SUMS
docker info >/dev/null
docker compose version
python3 deploy/lan/verify_bundle.py
docker load --input images.tar
python3 deploy/lan/verify_bundle.py --images
if [[ ! -e .env.lan ]]; then
    python3 deploy/lan/prepare_env.py
fi
chmod 600 .env.lan
printf '%s\n' 'Images loaded. Review .env.lan (server IP and names), then run bash deploy/lan/start.sh.'
