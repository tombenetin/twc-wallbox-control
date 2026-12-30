#!/bin/bash
set -eu
mkdir -p /tmp/twcbuild/out-slider-027
"${ARDUINO_CLI:-arduino-cli}" compile -j 4 --fqbn esp32:esp32:esp32s3:USBMode=hwcdc,CDCOnBoot=cdc,FlashSize=16M,FlashMode=dio,PSRAM=disabled,PartitionScheme=default --build-path /tmp/twcbuild/out-slider-027 twc
cp /tmp/twcbuild/out-slider-027/twc.ino.bin twc-0.1.17-baseline-ota-app.bin
