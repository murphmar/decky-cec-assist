#!/usr/bin/env bash
# Builds the plugin and packages it as a zip that Decky can install.
set -euo pipefail
cd "$(dirname "$0")"
NAME=cec-wake-guard
corepack pnpm install --frozen-lockfile >/dev/null
corepack pnpm run build >/dev/null
rm -rf out && mkdir -p "out/$NAME/dist"
cp dist/index.js "out/$NAME/dist/"
mkdir -p "out/$NAME/py_modules"
cp -r py_modules/wakeguard "out/$NAME/py_modules/"
find "out/$NAME/py_modules" -name __pycache__ -prune -exec rm -rf {} +
cp main.py plugin.json package.json LICENSE README.md CHANGELOG.md "out/$NAME/"
(cd out && zip -qr "$NAME.zip" "$NAME")
echo "out/$NAME.zip"
