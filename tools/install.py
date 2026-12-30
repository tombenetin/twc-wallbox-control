"""Verify the signed app locally. Upload once only when --upload is given."""

import argparse
import hashlib
import json
from pathlib import Path
import re
import runpy
import subprocess
from tempfile import TemporaryDirectory

DIRECTORY = Path(__file__).resolve().parent
PROJECT = DIRECTORY.parent
FIRMWARE = PROJECT / "firmware"
SOURCE = "0.1.16-baseline-ota"
UPGRADE_SOURCES = {SOURCE}
VERSION = "0.1.17-baseline-ota"
IMAGE = FIRMWARE / f"twc-{VERSION}-app.bin"
SIGNATURE = IMAGE.with_suffix(".bin.sig")
MAX_APP = 0x140000


def verify():
    image = IMAGE.read_bytes()
    signature = SIGNATURE.read_bytes()
    manifest = json.loads((FIRMWARE / "ota-manifest.json").read_text())
    digest = hashlib.sha256(image).hexdigest()
    if (
        not image or image[0] != 0xE9 or len(image) > MAX_APP
        or manifest["image"] != IMAGE.name
        or manifest["version"] != VERSION
        or manifest["size_bytes"] != len(image)
        or manifest["sha256"] != digest
        or manifest["signature_der_hex"] != signature.hex()
    ):
        raise RuntimeError("Manifest or app image validation failed")
    sketch = FIRMWARE / "twc" / "twc.ino"
    public_key = re.search(
        rb"-----BEGIN PUBLIC KEY-----\n[A-Za-z0-9+/=\n]+-----END PUBLIC KEY-----",
        sketch.read_bytes(),
    )
    if not public_key or public_key[0] not in image:
        raise RuntimeError("The OTA verification key differs from the trusted sketch")
    with TemporaryDirectory(prefix="twc027-key-") as directory:
        key = Path(directory) / "ota-public.pem"
        key.write_bytes(public_key[0] + b"\n")
        subprocess.run(
            ["openssl", "dgst", "-sha256", "-verify", str(key), "-signature", str(SIGNATURE)],
            input=image, check=True,
        )
    print(f"{IMAGE.name}  {len(image)} bytes  SHA256 {digest}", flush=True)
    return image, signature


def upload(image, signature):
    client = runpy.run_path(str(DIRECTORY / "wallbox.py"))
    transport = runpy.run_path(str(DIRECTORY / "ota_transport.py"))
    password = (Path.home() / ".config/twc-monitor/monitor").read_text()
    code, body = client["esp"](transport, password)
    if code != 200:
        raise RuntimeError(f"ESP status HTTP {code}")
    version, state = client["parse_status"](body)
    targets = {"app0": "app1", "app1": "app0"}
    destination = targets.get(state.get("ota_slot"))
    if (
        version not in UPGRADE_SOURCES or not destination or state.get("ota_inactive_slot") != destination
        or state.get("ota_state") != "valid" or state.get("ota_confirm_pending") != "0"
        or state.get("build") != "helianthus-slider-fast" or "ready=1 EN=0" not in body
    ):
        raise RuntimeError("Expected the valid 0.1.16 baseline in RX with an inactive OTA slot")
    connected = client["check_wallbox"](allow_alarm_49=False)
    diagnostic = client["diagnostic_mode"](connected)
    print(f"Uploading to {destination}; confirmation requires a separate request.", flush=True)
    challenge = client["challenge"](transport)
    code, body = transport["upload"](
        client["ESP"], challenge, password, image, signature, diagnostic,
    )
    print(f"Upload HTTP {code}: {body.decode(errors='replace').strip()}")
    return 0 if code == 200 else 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--upload", action="store_true", help="send one OTA upload without confirmation")
    args = parser.parse_args()
    image, signature = verify()
    return upload(image, signature) if args.upload else 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, ValueError, RuntimeError, subprocess.CalledProcessError) as error:
        raise SystemExit(f"STOP: {error}") from None
