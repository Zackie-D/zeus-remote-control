#!/bin/bash
set -euo pipefail
src="${1:-build/universal/Zeus Remote.app}"
dest="$HOME/Applications/Zeus Remote.app"
id=io.github.zackie-d.ZeusRemoteControl
check() {
    test "$(plutil -extract CFBundleIdentifier raw "$1/Contents/Info.plist")" = "$id"
    codesign --verify --strict --deep "$1"
}
check "$src"
mkdir -p "$HOME/Applications"
if [[ -e "$dest" ]]; then
    check "$dest"
    if pgrep -f -x "$dest/Contents/MacOS/Zeus" >/dev/null; then
        echo '请从菜单退出 Zeus Remote，再运行安装程序。正在运行的服务未中断。'
        exit 1
    fi
fi
stage=$(mktemp -d "$HOME/Applications/.zeus-stage.XXXXXX")
ditto "$src" "$stage/Zeus Remote.app"
check "$stage/Zeus Remote.app"
if [[ -e "$dest" ]]; then mv "$dest" "$stage/previous.inactive"; fi
if ! mv "$stage/Zeus Remote.app" "$dest" || ! check "$dest"; then
    if [[ -e "$dest" ]]; then mv "$dest" "$stage/incomplete.inactive"; fi
    if [[ -e "$stage/previous.inactive" ]]; then mv "$stage/previous.inactive" "$dest"; fi
    exit 1
fi
if [[ -d "$stage/previous.inactive" ]]; then
    echo "上一版已保留在 $stage/previous.inactive"
else
    rmdir "$stage"
fi
if [[ "${ZEUS_NO_OPEN:-0}" != 1 ]]; then open "$dest"; fi
