#!/usr/bin/env bash
# Builds the installable plugin: dist/hueforge_export-<version>.zip
set -euo pipefail
cd "$(dirname "$0")/.."
version=$(python3 -c 'import json; print(json.load(open("hueforge_export/plugin.json"))["version"])')
mkdir -p dist
out="dist/hueforge_export-${version}.zip"
rm -f "$out"
zip -q -r -X "$out" hueforge_export -x '*/__pycache__/*' '*.pyc'
echo "$out"
