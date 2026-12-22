#!/usr/bin/env bash
# Builds and packages the herdr Tab Switcher Alfred Workflow.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "${SCRIPT_DIR}"

echo "==> Checking required icon.png..."
if [ ! -f "icon.png" ]; then
    echo "Error: icon.png is missing!" >&2
    exit 1
fi

echo "==> Running tests..."
/usr/bin/python3 -m unittest discover -s tests -v

echo "==> Validating info.plist..."
if command -v plutil >/dev/null 2>&1; then
    plutil -lint info.plist
else
    /usr/bin/python3 -c "import plistlib; plistlib.load(open('info.plist', 'rb')); print('info.plist is valid XML')"
fi

echo "==> Preparing dist directory..."
mkdir -p dist
OUTPUT_FILE="${SCRIPT_DIR}/dist/herdr-tabs.alfredworkflow"
rm -f "${OUTPUT_FILE}"

echo "==> Assembling ${OUTPUT_FILE}..."
/usr/bin/python3 - << 'EOF'
import os
import zipfile

dist_file = os.path.abspath("dist/herdr-tabs.alfredworkflow")
base_dir = os.path.abspath(".")

files_to_pack = [
    "info.plist",
    "README.md",
    "LICENSE",
    "icon.png",
]

with zipfile.ZipFile(dist_file, "w", zipfile.ZIP_DEFLATED) as zf:
    for f in files_to_pack:
        if not os.path.exists(f):
            raise FileNotFoundError(f"Required file is missing: {f}")
        zf.write(f, arcname=f)

    for root, _, files in os.walk("src"):
        for file in files:
            if file.endswith(".pyc") or file.startswith("."):
                continue
            full_path = os.path.join(root, file)
            rel_path = os.path.relpath(full_path, base_dir)
            zf.write(full_path, arcname=rel_path)

print(f"Successfully packaged: {dist_file}")
EOF

echo "==> Build complete: dist/herdr-tabs.alfredworkflow"
