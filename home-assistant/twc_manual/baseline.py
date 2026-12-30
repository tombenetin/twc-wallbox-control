"""Read-only status bridge for the staged ESP32 firmware."""

import http.client
import json
from datetime import timedelta

from homeassistant.helpers.event import async_track_time_interval

from .client import BOX, ESP, ESP_DIGEST_LOCK, RECOVERY_FIRMWARE, authorization, challenge, request

JSON_STATUS_FIRMWARE = RECOVERY_FIRMWARE | {"0.1.3-baseline-ota", "0.1.5-baseline-ota", "0.1.6-baseline-ota"}
FIRMWARES = JSON_STATUS_FIRMWARE | {"0.1.0-baseline-ota", "0.1.1-baseline-ota", "0.1.2-baseline-ota"}
PHASE_KEYS = ("currentA_a", "currentB_a", "currentC_a")
ESP_SENSOR = "sensor.twc_esp_status"
LIMIT_SENSOR = "sensor.twc_installation_limit"
TEST_SENSOR = "sensor.twc_last_limit_test"
APPLIED_SENSOR = "sensor.twc_applied_limit"
CURRENT_SENSOR = "sensor.twc_phase_currents"


def get(host, path, headers=None, headers_only=False):
    connection = http.client.HTTPConnection(host, timeout=5)
    try:
        connection.request("GET", path, headers={"Connection": "close", **(headers or {})})
        response = connection.getresponse()
        header = response.getheader("WWW-Authenticate")
        return response.status, header, b"" if headers_only else response.read()
    finally:
        connection.close()


def esp_snapshot(password):
    with ESP_DIGEST_LOCK:
        code, header, _ = get(ESP, "/", headers_only=True)
        if code != 401:
            raise ValueError(f"Digest HTTP {code}")
        auth = authorization(challenge(header), password, "GET", "/", 1)
        code, _, body = get(ESP, "/", {"Authorization": auth})
    if code != 200:
        raise ValueError(f"ESP HTTP {code}")
    banner, *lines = body.decode().splitlines()
    prefix = "TWC-RS485-MONITOR v"
    if not banner.startswith(prefix):
        raise ValueError("ESP identity")
    version = banner[len(prefix):].split(" ", 1)[0]
    if version not in FIRMWARES:
        raise ValueError("ESP firmware does not expose baseline telemetry")
    return version, dict(line.split("=", 1) for line in lines if "=" in line)


def wallbox_snapshot():
    code, _, body = get(BOX, "/api/1/vitals")
    if code != 200:
        raise ValueError(f"Wallbox HTTP {code}")
    values = json.loads(body)
    currents = [values.get(key) for key in PHASE_KEYS]
    alerts = values.get("current_alerts")
    if any(type(amps) not in (float, int) or not 0 <= amps for amps in currents):
        raise ValueError("Phase currents missing")
    if not isinstance(alerts, list):
        raise ValueError("Wallbox alerts missing")
    return currents, alerts, values.get("contactor_closed")


def async_setup_baseline(hass, password):
    esp_busy = False
    wallbox_busy = False

    def publish(entity, state, name, **details):
        hass.states.async_set(entity, state, {"friendly_name": name, **details})

    async def update_esp(_now=None):
        nonlocal esp_busy
        if esp_busy:
            return
        esp_busy = True
        try:
            version, data = await hass.async_add_executor_job(esp_snapshot, password)
            publish(ESP_SENSOR, version, "Wallbox · ESP32", ota_state=data.get("ota_state"),
                    crc_ok=data.get("crc_ok"), uart_errors=data.get("errors"),
                    link_state=data.get("link_state"), control_reason=data.get("control_reason"))
            installation_reads = (
                ("test_installation_probe", "test_installation_max_a"),
                ("config_probe", "installation_max_output_current_a"),
            )
            installation = next(
                (data[field] for probe, field in installation_reads
                 if data.get(probe) == "typed-reply" and data.get(field, "").isdigit()),
                None,
            )
            applied = None
            if version in JSON_STATUS_FIRMWARE:
                control_state = await hass.async_add_executor_job(request, password, "status", None, None, True)
                installation = control_state.get("installation_max_output_current_a", installation)
                applied = control_state.get("temporary_limit_a")
            publish(APPLIED_SENSOR, "unknown" if applied is None else applied,
                    "Wallbox · Potvrdený pracovný limit", unit_of_measurement="A")
            publish(LIMIT_SENSOR, installation if installation is not None else "unknown",
                    "Wallbox · Posledný odčítaný inštalačný limit", unit_of_measurement="A")
            publish(TEST_SENSOR, data.get("test_stage", "unknown"), "Wallbox · Posledný test limitu",
                    potvrdeny_docasny_limit_a=(
                        10 if data.get("test_active_verified") == "1" else None
                    ),
                    vyprsanie_potvrdene=data.get("test_expiry_verified") == "1")
        except (OSError, ValueError, http.client.HTTPException):
            publish(APPLIED_SENSOR, "unavailable", "Wallbox · Potvrdený pracovný limit",
                    unit_of_measurement="A")
            publish(ESP_SENSOR, "unavailable", "Wallbox · ESP32")
            publish(LIMIT_SENSOR, "unavailable", "Wallbox · Posledný odčítaný inštalačný limit",
                    unit_of_measurement="A")
            publish(TEST_SENSOR, "unavailable", "Wallbox · Posledný test limitu")
        finally:
            esp_busy = False

    async def update_wallbox(_now=None):
        nonlocal wallbox_busy
        if wallbox_busy:
            return
        wallbox_busy = True
        try:
            currents, alerts, contactor = await hass.async_add_executor_job(wallbox_snapshot)
            publish(CURRENT_SENSOR, " / ".join(f"{amps:.1f}" for amps in currents),
                    "Wallbox · L1 / L2 / L3", L1_a=currents[0], L2_a=currents[1], L3_a=currents[2],
                    alarmy=alerts, stykac_zopnuty=contactor)
        except (OSError, ValueError, http.client.HTTPException):
            publish(CURRENT_SENSOR, "unavailable", "Wallbox · L1 / L2 / L3")
        finally:
            wallbox_busy = False

    async_track_time_interval(hass, update_esp, timedelta(seconds=10))
    async_track_time_interval(hass, update_wallbox, timedelta(seconds=5))
    hass.async_create_task(update_esp(), "Wallbox ESP32 telemetry")
    hass.async_create_task(update_wallbox(), "Wallbox phase currents")
