#!/bin/bash
set -euo pipefail
umask 077
if [[ ! -x "$HOME/miniforge3/bin/conda" ]]; then
    if [[ -e "$HOME/miniforge3" ]]; then echo '已存在 miniforge3 目录，请检查后重试。'; exit 1; fi
    tmp=$(mktemp -d)
    trap 'rm -rf -- "$tmp"' EXIT
    cd "$tmp"
    file="Miniforge3-Linux-$(uname -m).sh"
    url="https://github.com/conda-forge/miniforge/releases/latest/download/$file"
    curl --fail --location --proto '=https' --proto-redir '=https' "$url" -o "$file"
    curl --fail --location --proto '=https' --proto-redir '=https' "$url.sha256" -o checksum
    printf '%s  %s\n' "$(awk 'NR==1 {print $1}' checksum)" "$file" | sha256sum -c -
    bash "$file" -b -p "$HOME/miniforge3"
    cd "$HOME"
fi
conda="$HOME/miniforge3/bin/conda"
if [[ ! -d "$HOME/miniforge3/envs/mujoco" ]]; then
    "$conda" create -y -n mujoco python=3.12 pip
    "$conda" run -n mujoco python -m pip install 'mujoco>=4.1' mujoco-studio pillow
fi
"$conda" run -n mujoco python -c 'import mujoco, mujoco.studio.viewer; print("MuJoCo",mujoco.__version__)'
