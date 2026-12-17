#!/bin/bash
# Run CUDA in an isolated container with read-only access to our Miniforge test env.
set -eu
exec "$HOME/.local/share/zeus-remote/bin/zeus-gpu-run" --rm --pull=never --network=none \
    --mount "type=bind,src=$HOME/miniforge3/envs/ai,dst=/opt/ai,ro" \
    --mount "type=bind,src=$HOME/.local/share/zeus-remote/examples/gpu_check.py,dst=/app/gpu_check.py,ro" \
    -e PYTHONDONTWRITEBYTECODE=1 -e HOME=/tmp \
    zeus-check:local /opt/ai/bin/python /app/gpu_check.py
