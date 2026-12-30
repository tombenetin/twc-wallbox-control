#!/usr/bin/env bash
set -eu
cd -- "$(dirname -- "${BASH_SOURCE[0]}")"
fqbn='esp32:esp32:esp32s3:USBMode=hwcdc,CDCOnBoot=cdc,FlashSize=16M,FlashMode=dio,PSRAM=disabled,PartitionScheme=default'
cli="${ARDUINO_CLI:-arduino-cli}"
"$cli" compile --fqbn "$fqbn" --build-path "$PWD/build" twc
if [[ $# == 1 ]]; then
  "$cli" upload --fqbn "$fqbn" --port "$1" --input-dir "$PWD/build" twc
fi
