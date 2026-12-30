#pragma once
#include <stdint.h>

class LinkRecovery {
 public:
  enum State { HEALTHY, QUARANTINE, READ_ONLY, BLOCKED };
  static constexpr uint32_t QUIET_MS = 30000;
  static constexpr uint32_t POLL_GAP_MS = 5000;

  State state = HEALTHY;
  const char *lastError = nullptr;
  uint32_t errorAt = 0;
  uint32_t quietAt = 0;
  unsigned frames = 0;

  void interrupt(uint32_t now, const char *why, bool uartError, bool hard) {
    if (uartError) {
      lastError = why;
      errorAt = now;
      if (failures < 3) ++failures;
    }
    resetEvidence(now);
    haveMeter = false;
    if (state == BLOCKED || hard || failures >= 3) state = BLOCKED;
    else state = QUARANTINE;
  }

  void observeMeter(uint32_t now) { haveMeter = true; lastMeter = now; }

  bool silent(uint32_t now) const { return haveMeter && now - lastMeter > POLL_GAP_MS; }

  void observePair(uint32_t now) {
    observeMeter(now);
    if (havePair && now - lastPair > POLL_GAP_MS) resetEvidence(now);
    havePair = true;
    lastPair = now;
    if (state != QUARANTINE) return;
    if (frames < 20) frames += 2;
    if (frames >= 20 && now - quietAt >= QUIET_MS) state = READ_ONLY;
  }

  bool stale(uint32_t now) const { return havePair && now - lastPair > POLL_GAP_MS; }
  bool collecting() const { return state == QUARANTINE || state == READ_ONLY; }
  bool readsAllowed() const { return state == HEALTHY || state == READ_ONLY; }

  bool authorize(uint32_t now) {
    if (state != READ_ONLY || !havePair || stale(now)) return false;
    state = HEALTHY;
    failures = 0;
    return true;
  }

  const char *name() const {
    switch (state) {
      case HEALTHY: return "healthy";
      case QUARANTINE: return "quarantine";
      case READ_ONLY: return "read_only_recovery";
      default: return "blocked";
    }
  }

 private:
  uint32_t lastPair = 0;
  unsigned failures = 0;
  bool havePair = false, haveMeter = false;
  uint32_t lastMeter = 0;

  void resetEvidence(uint32_t now) {
    quietAt = now;
    frames = 0;
    havePair = false;
  }
};

inline bool expiredProvisional(int amps, int ttl, int inhibit, int reported) {
  return amps == 32 && ttl == -1 && inhibit <= 0 && reported == 32;
}
