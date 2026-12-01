#!/usr/bin/env bash
# Wrapper fino: toda a lógica vive no pacote tgclone.
set -euo pipefail
cd "$(dirname "$0")"
exec python3 -m tgclone "$@"
