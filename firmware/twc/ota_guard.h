#pragma once
#include <ArduinoJson.h>

inline bool parkedForUpdate(const JsonDocument &state, bool connected) {
  if (!state["vehicle_connected"].is<bool>() ||
      state["vehicle_connected"].as<bool>() != connected ||
      !state["contactor_closed"].is<bool>() ||
      state["contactor_closed"].as<bool>() ||
      !state["current_alerts"].is<JsonArrayConst>()) {
    return false;
  }

  // This exception concerns only updates to the external ESP32.
  for (JsonVariantConst alert : state["current_alerts"].as<JsonArrayConst>()) {
    if (!alert.is<int>() || alert.as<int>() != 49) return false;
  }
  for (const char *key : {"currentA_a", "currentB_a", "currentC_a", "vehicle_current_a"}) {
    const auto current = state[key];
    if (!current.is<float>()) return false;
    const float amps = current.as<float>();
    if (!(amps >= 0.0f && amps < 1.0f)) return false;
  }
  return true;
}
