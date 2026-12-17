#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/.."
app="build/universal/Zeus Remote.app"
if [[ "${1:-}" != --no-build ]]; then scripts/build.sh universal; fi
codesign --verify --strict --deep "$app"
ver=$(plutil -extract CFBundleShortVersionString raw "$app/Contents/Info.plist")
for file in "$app/Contents/MacOS/Zeus" "$app/Contents/Helpers/"*; do lipo "$file" -verify_arch x86_64 arm64; done
mkdir -p dist
zip="Zeus-Remote-$ver-macOS-universal.zip"
ditto -c -k --norsrc --keepParent "$app" "dist/$zip"
temp=$(mktemp -d "$PWD/build/verify.XXXXXX")
trap 'rm -rf -- "$temp"' EXIT
ditto -x -k "dist/$zip" "$temp"
codesign --verify --strict --deep "$temp/Zeus Remote.app"
(cd dist && shasum -a 256 "$zip" > "$zip.sha256" && shasum -a 256 -c "$zip.sha256")
