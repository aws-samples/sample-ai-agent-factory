#!/usr/bin/env bash
# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
#
# Builds dist/ ready to be zipped as an AWS Lambda package (arm64, Python 3.13).
# boto3/botocore are bundled at the versions pinned in requirements.txt because
# the SDK inside the Lambda runtime can be older than the Agent Registry service.
#
# The package carries one golden-path catalog, dist/catalog/golden-paths.json,
# which the read API serves at /catalog/golden-paths. It is the blueprint's own
# blueprints/golden-paths.json unless GOLDEN_PATHS_FILE names another file of
# the same shape (schemas/golden-paths-1.0.json):
#
#   GOLDEN_PATHS_FILE=/path/to/golden-paths.json ./build.sh
set -euo pipefail

# A relative GOLDEN_PATHS_FILE is relative to where the build was started, so it is made
# absolute before the directory changes.
if [ -n "${GOLDEN_PATHS_FILE:-}" ]; then
  case "$GOLDEN_PATHS_FILE" in
    /*) ;;
    *) GOLDEN_PATHS_FILE="$PWD/$GOLDEN_PATHS_FILE" ;;
  esac
fi

cd "$(dirname "$0")"
PYTHON="${PYTHON:-python3}"
GOLDEN_PATHS_FILE="${GOLDEN_PATHS_FILE:-../../../blueprints/golden-paths.json}"

if [ ! -f "$GOLDEN_PATHS_FILE" ]; then
  echo "build.sh: the golden-path catalog was not found at $GOLDEN_PATHS_FILE" >&2
  echo "build.sh: it is blueprints/golden-paths.json of the blueprint, or the file GOLDEN_PATHS_FILE names" >&2
  exit 1
fi

rm -rf dist
mkdir -p dist

"$PYTHON" -m pip install \
  --platform manylinux2014_aarch64 \
  --implementation cp \
  --python-version 3.13 \
  --only-binary=:all: \
  --target dist \
  --upgrade \
  --quiet \
  -r requirements.txt

cp -R portal_api dist/portal_api
cp handler.py registrar_handler.py approver_handler.py containment_handler.py sweep_handler.py authorizer_handler.py dist/
mkdir -p dist/schemas
cp schemas/*.json dist/schemas/
mkdir -p dist/catalog
cp "$GOLDEN_PATHS_FILE" dist/catalog/golden-paths.json

# A catalog that breaks its contract would make /catalog/golden-paths answer 500 in every
# deployment of this package, so the build stops here instead. The check is the API's own reader
# (portal_api/golden_paths.py, which needs the standard library only) on the file that was just
# put in the package. Exit status 3 means the reader could not be loaded with this interpreter:
# that is said, and it does not stop the build.
status=0
"$PYTHON" -B -c '
import sys

try:
    from portal_api import golden_paths
    from portal_api.config import ConfigError
except Exception as exc:
    print(f"build.sh: the golden-path catalog was not checked ({type(exc).__name__}: {exc})", file=sys.stderr)
    sys.exit(3)
try:
    catalog = golden_paths.load_file(sys.argv[1])
except ConfigError as exc:
    print(f"build.sh: {exc}", file=sys.stderr)
    sys.exit(1)
print(f"Golden-path catalog: {len(catalog.paths)} golden path(s)")
' dist/catalog/golden-paths.json || status=$?
if [ "$status" -eq 3 ]; then
  echo "build.sh: continuing with a golden-path catalog that was not checked" >&2
elif [ "$status" -ne 0 ]; then
  echo "build.sh: stopped, the golden-path catalog from $GOLDEN_PATHS_FILE cannot be shipped" >&2
  rm -rf dist
  exit 1
fi

find dist -type d -name "__pycache__" -prune -exec rm -rf {} +
find dist -type d -name "tests" -path "*/site-packages/*" -prune -exec rm -rf {} + 2>/dev/null || true
rm -rf dist/bin

echo "Built $(pwd)/dist"
