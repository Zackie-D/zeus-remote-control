#!/bin/sh
set -eu
. /etc/os-release
echo "Container OK: $PRETTY_NAME / $(uname -m)"
if command -v nvidia-smi >/dev/null; then
    nvidia-smi --query-gpu=name,memory.total,driver_version --format=csv
fi
