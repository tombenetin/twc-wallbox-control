#!/usr/bin/env bash
set -eu
cd -- "$(dirname -- "${BASH_SOURCE[0]}")"
fqbn='esp32:esp32:esp32s3:USBMode=hwcdc,CDCOnBoot=cdc,FlashSize=16M,FlashMode=dio,PSRAM=disabled,PartitionScheme=default'
cli="${ARDUINO_CLI:-arduino-cli}"
if ! "$cli" core list | awk '$1 == "esp32:esp32" && $2 == "3.3.13" { found = 1 } END { exit !found }'; then
  echo "Arduino ESP32 3.3.13 is required for the Digest concurrency fix." >&2
  exit 1
fi
"$cli" compile --fqbn "$fqbn" --build-path "$PWD/build" twc
if [[ $# == 1 ]]; then
  "$cli" upload --fqbn "$fqbn" --port "$1" --input-dir "$PWD/build" twc
fi
