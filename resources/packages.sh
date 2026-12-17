#!/bin/bash
set -euo pipefail
if [[ ! -f /etc/os-release ]]; then echo "无法识别发行版。"; exit 1; fi
source /etc/os-release
if [[ "$ID" != ubuntu ]]; then
    echo '自动安装软件包支持 Ubuntu。其他 Linux 请使用 SSH 和 VS Code 快速连接。'
    exit 1
fi
packages=(git openssh-client curl ca-certificates tmux python3 python3-venv zsh zsh-autosuggestions zsh-syntax-highlighting)
if [[ "$1" == desktop ]]; then
    packages+=(terminator tigervnc-scraping-server tigervnc-tools tigervnc-standalone-server
        xauth x11-utils x11-xserver-utils xfwm4 xfce4-settings xfdesktop4 xfce4-panel dbus-x11)
fi
missing=()
for pkg in "${packages[@]}"; do
    if ! dpkg-query -W -f='${Status}' "$pkg" 2>/dev/null | grep -q 'install ok installed'; then missing+=("$pkg"); fi
done
if (( ${#missing[@]} )); then
    printf '将补齐以下 Ubuntu 组件：%s\n' "${missing[*]}"
    admin=()
    if (( EUID != 0 )); then admin=(sudo); fi
    "${admin[@]}" apt-get update
    "${admin[@]}" apt-get install --no-remove -y --no-install-recommends "${missing[@]}"
fi
python3 -c 'import sys; assert sys.version_info >= (3,9), "需要 Python 3.9 或更高版本"'
