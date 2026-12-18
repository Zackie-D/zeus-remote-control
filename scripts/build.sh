#!/bin/bash
# Produce a local, ad-hoc signed app. No network or account required.
set -euo pipefail
cd "$(dirname "$0")/.."
export COPYFILE_DISABLE=1
mode=${1:-universal}
case "$mode" in
    universal) arches=(arm64 x86_64) ;;
    local|test) arches=("$(uname -m)") ;;
    *) echo 'Usage: scripts/build.sh [universal|local|test]' >&2; exit 2 ;;
esac
mkdir -p build
temp=$(mktemp -d "$PWD/build/stage.XXXXXX")
trap 'rm -rf -- "$temp"' EXIT
app="$temp/Zeus Remote.app"
res="$app/Contents/Resources"
helpers="$app/Contents/Helpers"
mkdir -p "$res/sync" "$app/Contents/MacOS" "$helpers"
cp Info.plist "$app/Contents/"
plutil -lint "$app/Contents/Info.plist"
project="$PWD"
(cd "$temp"; /usr/bin/swift "$project/icon.swift"; /usr/bin/iconutil -c icns Zeus.iconset -o "$res/Zeus Remote.icns")
cp "$temp/Zeus.iconset/icon_128x128.png" "$res/Brand.png"
cp resources/{driver.py,adapt.py,adapt_remote.py,code_settings.py,install_remote.py,app_routes.py,proxy_local.py,proxy_remote.py,packages.sh,Guide.html} "$res/"
cp sync/{client.py,zeusfiles14.py} "$res/sync/"
# Copy a fixed list so an editor backup, local config or cache cannot enter the app.
while IFS= read -r item; do
    [[ "$item" == remote/* && -f "$item" && ! -L "$item" ]] || exit 3
    mkdir -p "$res/$(dirname "$item")"
    cp "$item" "$res/$item"
done < scripts/remote-files.txt
/usr/bin/python3 - "$res" <<'PY'
from pathlib import Path
import sys
for p in Path(sys.argv[1]).rglob("*.py"):
    compile(p.read_bytes(),str(p),"exec")
PY
sources=(src/*.swift)
opts=(-O -whole-module-optimization)
if [[ "$mode" == test ]]; then sources+=(tests/Menu.swift); opts=(-DTESTBUILD); fi
main=(); prompt=(); inspector=()
for arch in "${arches[@]}"; do
    echo "Building Zeus Remote · $arch"
    target="$arch-apple-macos14.0"
    swiftc -swift-version 5 -target "$target" "${opts[@]}" "${sources[@]}" -o "$temp/Zeus.$arch"
    swiftc -swift-version 5 -target "$target" -O scripts/Prompt.swift -o "$temp/Prompt.$arch"
    cc -Os -target "$target" sync/inspect-source.c -o "$temp/inspect.$arch"
    main+=("$temp/Zeus.$arch")
    prompt+=("$temp/Prompt.$arch")
    inspector+=("$temp/inspect.$arch")
done
lipo -create "${main[@]}" -output "$app/Contents/MacOS/Zeus"
lipo -create "${prompt[@]}" -output "$helpers/ZeusPrompt"
lipo -create "${inspector[@]}" -output "$helpers/inspect-source"
for obj in "$helpers/"* "$app"; do codesign --force --sign - --timestamp=none "$obj"; done
codesign --verify --deep --strict "$app"
dest="build/$mode/Zeus Remote.app"
mkdir -p "build/$mode"
if [[ -d "$dest" ]]; then mv "$dest" "$temp/prior"; fi
mv "$app" "$dest"
echo "$dest"
