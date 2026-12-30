#!/usr/bin/env bash
set -euo pipefail

if [[ $# != 1 ]]; then
  echo "Usage: bash tools/configure-ota-key.sh /path/to/signing.key" >&2
  exit 2
fi

project_root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
header="$project_root/firmware/twc/ota_public_key.local.h"
public_key="$(openssl pkey -in "$1" -pubout)"
(
  set -o noclobber
  printf '#pragma once\nstatic const char OTA_PUBLIC_KEY[] = R"KEY(%s)KEY";\n' "$public_key" > "$header"
)
