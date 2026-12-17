#!/bin/bash
set -euo pipefail
umask 077
root="$HOME/.local/share/zeus-remote"
mkdir -p "$HOME/zeus"
if [[ ! -r "$HOME/.oh-my-zsh/oh-my-zsh.sh" && ! -r "$root/oh-my-zsh/oh-my-zsh.sh" ]]; then
    if ! GIT_TERMINAL_PROMPT=0 timeout 60 git clone --depth 1 https://github.com/ohmyzsh/ohmyzsh.git "$root/oh-my-zsh"; then
        echo '未能下载 Oh My Zsh，使用系统 Zsh 和本地插件。网络恢复后可重新运行。'
    fi
fi
if [[ "$1" == desktop ]]; then
    command -v X0tigervnc >/dev/null || test -x "$HOME/.local/opt/zeus-tigervnc-1.13.1/usr/bin/X0tigervnc"
    target="$HOME/.config/systemd/user"
    mkdir -p "$target"
    for unit in "$root"/services/zeus-*.service; do
        dest="$target/zeus-remote-${unit##*/zeus-}"
        if [[ -e "$dest" ]] && ! cmp -s "$unit" "$dest"; then
            cp -p "$dest" "$dest.backup-$(date +%Y%m%d%H%M%S)"
        fi
        install -m600 "$unit" "$dest"
    done
    systemctl --user daemon-reload
    echo '桌面组件已安装。请在 Ubuntu 登录 GNOME Xorg 会话并保持显示输出。'
fi
echo '未修改系统登录 Shell、桌面登录方式、Docker 服务或显卡驱动。'
