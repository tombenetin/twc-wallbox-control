"""Read-only wallbox checks and ESP status helpers used by the OTA uploader."""
import http.client
import json
import urllib.request

ESP = "192.0.2.207"
WALLBOX = "http://192.0.2.140"
CURRENT_KEYS = ("currentA_a", "currentB_a", "currentC_a", "vehicle_current_a")

def check_wallbox(allow_alarm_49, expected_connected=None):
    with urllib.request.urlopen(f"{WALLBOX}/api/1/vitals", timeout=5) as response:
        state = json.load(response)
    connected = state.get("vehicle_connected")
    contactor = state.get("contactor_closed")
    alerts = state.get("current_alerts")
    allowed = {49} if allow_alarm_49 else set()
    print(f"Wallbox connected={connected} contactor={contactor} alerts={alerts}")
    if (
        type(connected) is not bool
        or (expected_connected is not None and connected != expected_connected)
        or contactor is not False
        or not isinstance(alerts, list)
        or any(type(alert) is not int or alert not in allowed for alert in alerts)
        or any(type(state.get(k)) not in (int, float) or not 0 <= state[k] < 1 for k in CURRENT_KEYS)
    ):
        raise RuntimeError("Wallbox did not meet OTA conditions")
    return connected


def challenge(transport):
    connection = http.client.HTTPConnection(ESP, timeout=8)
    try:
        connection.request("GET", "/", headers={"Connection": "close"})
        response = connection.getresponse()
        if response.status != 401:
            raise RuntimeError(f"Expected HTTP 401 Digest challenge, got {response.status}")
        return transport["challenge"](response.getheader("WWW-Authenticate"))
    finally:
        connection.close()


def esp(transport, password, path="/", method="GET", diagnostic=None):
    auth = transport["authorization"](challenge(transport), password, method, path, 1)
    headers = {"Connection": "close", "Authorization": auth}
    if diagnostic:
        headers["X-TWC-Diagnostic"] = diagnostic
    connection = http.client.HTTPConnection(ESP, timeout=10)
    try:
        connection.request(method, path, headers=headers)
        response = connection.getresponse()
        return response.status, response.read().decode(errors="replace").strip()
    finally:
        connection.close()


def parse_status(text):
    banner, *lines = text.splitlines()
    version = banner.split(" v", 1)[1].split(" ", 1)[0] if " v" in banner else ""
    return version, dict(line.split("=", 1) for line in lines if "=" in line)


def diagnostic_mode(connected):
    return "vehicle-connected-idle" if connected else "vehicle-unplugged"
