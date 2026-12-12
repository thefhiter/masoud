// What show.h needs from the ESP32, faked on a PC for tools/show_preview.cpp.
// audio:: plays a made-up beat (kick, snare, hats, bass at 116 BPM) so the
// spectrum and the beat detector see something like music.
#pragma once
#include <math.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <ctype.h>

static uint32_t previewMs = 0;
static bool previewMusic = true;
inline uint32_t millis() { return previewMs; }
inline uint32_t esp_random() { return 12345; }

namespace audio {
inline void pump() {}
inline bool sounding() { return previewMusic; }
// The fake song at sample n (8 kHz), -1..1.
inline float sample(uint32_t n) {
  const float rate = 8000, beat = 60.0f / 116;
  float t = n / rate, bt = fmodf(t, beat), et = fmodf(t, beat / 2);
  int b = (int)(t / beat);
  float kick = sinf(6.2832f * (60 + 160 * expf(-bt * 30)) * bt) * expf(-bt * 9);
  float hat = ((n * 1103515245u + 12345u) >> 16 & 255) / 128.0f - 1;
  hat *= expf(-et * 60) * 0.25f;
  float snare = (b % 2) ? (((n * 2654435761u) >> 20 & 255) / 128.0f - 1) * expf(-bt * 18) * 0.5f : 0;
  float bass = (fmodf(t * 110, 1.0f) < 0.5f ? 0.2f : -0.2f) * (0.6f + 0.4f * expf(-bt * 6));
  return kick * 0.7f + hat + snare + bass;
}
inline void snapshot(uint8_t *out, uint16_t n) {
  uint32_t end = previewMs * 8;               // 8 samples per ms
  for (uint16_t i = 0; i < n; i++) {
    float v = previewMusic ? sample(end - n + i) : 0;
    int s = 128 + (int)(v * 100);
    out[i] = s < 0 ? 0 : s > 255 ? 255 : s;
  }
}
}  // namespace audio
