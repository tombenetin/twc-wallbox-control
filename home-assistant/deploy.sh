#!/usr/bin/env bash
set -euo pipefail

release_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
source_dir="$release_dir/twc_manual"
host=root@192.0.2.224
stage=$(ssh -o BatchMode=yes "$host" 'mktemp -d /root/twc-stage/slider0229.XXXXXX')
scp -q -o BatchMode=yes "$source_dir"/{__init__.py,baseline.py,client.py,manifest.json,services.yaml} \
  "$release_dir"/{force-reboot-button.yaml,add-force-reboot-card.py} "$host:$stage/"

ssh -o BatchMode=yes "$host" bash -s -- "$stage" <<'REMOTE'
set -eu
stage=$1
config=/usr/share/hassio/homeassistant
component="$config/custom_components/twc_manual"
package="$config/packages/twc_manual.yaml"
dashboard="$config/.storage/lovelace.modern_home"
python3 - "$component/manifest.json" <<'PY'
import json
import sys
from pathlib import Path
import urllib.request

version = json.loads(Path(sys.argv[1]).read_text())["version"]
if version != "0.2.28":
    raise SystemExit(f"Expected HA integration 0.2.28, found {version}")
with urllib.request.urlopen("http://192.0.2.140/api/1/vitals", timeout=5) as response:
    state = json.load(response)
if state.get("contactor_closed") is not False:
    raise SystemExit("Wallbox contactor must be open before restarting HA")
print("Wallbox contactor open. Installing HA integration 0.2.29.", flush=True)
PY

cp -a "$component" "$stage/backup"
cp -a "$package" "$stage/package.backup"
cp -a "$dashboard" "$stage/dashboard.backup"
restore() {
    cp -a "$stage/backup/." "$component/"
    cp -a "$stage/package.backup" "$package"
    cp -a "$stage/dashboard.backup" "$dashboard"
}
printf 'Backup: %s/backup\n' "$stage"
install -m 644 "$stage/__init__.py" "$stage/baseline.py" "$stage/client.py" "$stage/manifest.json" "$stage/services.yaml" "$component/"
if ! python3 "$stage/add-force-reboot-card.py" "$package" "$dashboard" "$stage/force-reboot-button.yaml"; then
    restore
    exit 1
fi
if ! ha core check >"$stage/check.log" 2>&1; then
    restore
    tail -c 2500 "$stage/check.log"
    exit 1
fi
printf 'Configuration check passed. Restarting HA Core.\n'
if ! ha core restart >"$stage/restart.log" 2>&1; then
    restore
    ha core restart >"$stage/recovery.log" 2>&1 || true
    tail -c 2500 "$stage/restart.log"
    exit 1
fi

for attempt in $(seq 1 20); do
    if docker exec homeassistant python -c 'import urllib.request; assert urllib.request.urlopen("http://127.0.0.1:8123/",timeout=3).status==200' 2>/dev/null; then
        printf 'HA 0.2.29 deployed. Core HTTP 200.\n'
        exit 0
    fi
    sleep 3
done
printf 'HA Core HTTP check timed out. Backup: %s/backup\n' "$stage" >&2
exit 1
REMOTE
