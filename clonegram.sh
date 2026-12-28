#!/usr/bin/env bash
# Thin wrapper: all the logic lives in the clonegram package.
set -euo pipefail
cd "$(dirname "$0")"
exec python3 -m clonegram "$@"
