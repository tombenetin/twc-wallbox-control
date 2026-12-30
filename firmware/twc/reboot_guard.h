#pragma once
#include <stdint.h>
#include "ota_guard.h"

inline bool staleKnownLeaseForReboot(int verifiedAmps, uint32_t ageMs, bool chargeInFlight) {
  return !chargeInFlight && verifiedAmps >= 3 && verifiedAmps <= 16 && ageMs >= 75000;
}

inline bool parkedForReboot(const JsonDocument &state) {
  return state["vehicle_connected"].is<bool>() &&
      parkedForUpdate(state,state["vehicle_connected"].as<bool>());
}
