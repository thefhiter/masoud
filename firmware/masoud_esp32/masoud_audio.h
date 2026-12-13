// Masoud's voice on the ESP32: 16 kHz mu-law audio, played as 10-bit PWM on GPIO25.
// Format "v2" (tools/masoud_say.py FORMATS): the PC sends G.711 mu-law bytes at 16 kHz over
// 921600 baud; a 256-entry table turns each into a 16-bit sample. Twice the bandwidth of the
// first 8 kHz 8-bit version (the "s", "sh", "f" come back), about 13 bits of quality from
// 8-bit codes, and no need to squash his voice: it sounds like a person, not a phone.
//
// Wiring without an amp (one resistor, start here):
//   GPIO25 --[100 ohm]-- speaker wire 1,  speaker wire 2 -- GND
//   100 to 220 ohm, never less than 100: the pin gives at most ~30 mA.
// Wiring with a PAM8403 amp (louder):
//   GPIO25 --[1k]--+-- amp L input     (+ 10 nF from the input to GND)
//   5V/VIN -> amp VCC, GND -> amp GND, speaker -> L+ and L- (never L- to GND)
// The output rests at 0 V when quiet and fades up to mid level around each
// sound, so no current flows through a direct speaker in silence, no pop.
//
//   MCPWM    10-bit PWM on GPIO25 at 78.125 kHz (80 MHz / 1024), far above hearing
//   clock    the PWM's own period-start interrupt (on core 0, away from the screen) leaves a
//            smoothed value for every period: the 16 kHz samples are taken to 64 kHz by two
//            half-band filters, then drawn as straight lines.
//
// Why: the first v2 firmware wrote a sample from a 16 kHz timer into an LEDC PWM, which only
// takes a new duty at a period start (12.8 us): samples lasted 4 or 5 periods in a fixed
// pattern, timing jitter that works like a ring modulator, the classic robot-voice effect.
// Simulated on a Hedi sentence (D:/masoud/tmp/sim_dac.py): junk 30 dB under the voice and
// copies of it at 8-20 kHz only 16 dB down. Smoothed, one value per period: 53 dB and 34 dB.
// 'i' switches to a plain staircase for a listening A/B, 'p' prints the interrupt's cost.
//
// Two sources, the stream wins:
//   * chirps synthesized right here, one per mood (no PC needed)
//   * speech streamed from the PC over USB serial (tools/masoud_say.py),
//     with credit flow control at 921600 baud: the PC sends 0x01, the robot
//     answers OK:START and one 0x06 credit per free CHUNK; the PC sends
//     exactly CHUNK bytes per credit. A 250 ms gap ends the stream
//     (OK:IDLE:<underruns>).
#pragma once
#include <Arduino.h>
#include <driver/gpio.h>
#include <esp_cpu.h>
#include <driver/mcpwm_prelude.h>   // the speaker PWM: double-buffered, one value per period

// Talk only: the mood chirps are off unless built with -DMASOUD_CHIRPS=1.
// His voice then comes only from the PC (tools/masoud_live.py speaks each mood).
#ifndef MASOUD_CHIRPS
#define MASOUD_CHIRPS 0
#endif

#ifndef SPEAKER_PIN
#define SPEAKER_PIN 25
#endif

namespace audio {

const uint16_t RATE = 16000;
const uint16_t RING = 8192;             // 512 ms of sound: the ESP32 has the RAM the Uno lacked
const uint8_t CHUNK = 32;
const uint8_t CREDIT = 0x06;
const uint8_t START = 0x01;             // byte that switches serial into stream mode
const uint16_t IDLE_MS = 250, GRACE_MS = 4000, PREBUFFER = 800;   // 50 ms before it starts

// ---- synthesized chirps -----------------------------------------------------

enum Wave : uint8_t { TRI, SQUARE, REST };
struct Note { uint16_t f0, f1, ms; uint8_t wave, vol; };   // sweep f0 -> f1 Hz

#define N(f0, f1, ms, w, v) {f0, f1, ms, w, v}
const Note S_HELLO[] = {N(520, 880, 90, TRI, 190), N(880, 1320, 120, TRI, 190), N(0, 0, 40, REST, 0),
                        N(1320, 1180, 90, TRI, 170), {0, 0, 0, 0, 0}};
const Note S_HAPPY[] = {N(700, 1200, 70, TRI, 190), N(0, 0, 30, REST, 0), N(900, 1500, 110, TRI, 190), {0, 0, 0, 0, 0}};
const Note S_SAD[] = {N(620, 380, 380, TRI, 150), N(380, 300, 260, TRI, 120), {0, 0, 0, 0, 0}};
const Note S_ANGRY[] = {N(140, 120, 160, SQUARE, 150), N(0, 0, 40, REST, 0), N(150, 110, 220, SQUARE, 150), {0, 0, 0, 0, 0}};
const Note S_SURPRISED[] = {N(300, 1400, 140, TRI, 200), N(1400, 1300, 80, TRI, 170), {0, 0, 0, 0, 0}};
const Note S_SLEEPY[] = {N(220, 160, 500, TRI, 110), N(0, 0, 120, REST, 0), N(200, 150, 600, TRI, 90), {0, 0, 0, 0, 0}};
const Note S_LOVE[] = {N(800, 1000, 140, TRI, 170), N(0, 0, 40, REST, 0), N(1000, 800, 200, TRI, 170), {0, 0, 0, 0, 0}};
const Note S_SUSPICIOUS[] = {N(500, 520, 120, TRI, 170), N(0, 0, 90, REST, 0), N(480, 700, 160, TRI, 180), {0, 0, 0, 0, 0}};
const Note S_DIZZY[] = {N(600, 1100, 120, TRI, 180), N(1100, 500, 120, TRI, 180), N(500, 1000, 120, TRI, 180),
                        N(1000, 450, 120, TRI, 170), N(450, 900, 140, TRI, 160), {0, 0, 0, 0, 0}};
// Speaker check: 1.5 s of full-swing 1 kHz square, the loudest this wiring can make.
const Note S_TEST[] = {N(1000, 1000, 1500, SQUARE, 255), {0, 0, 0, 0, 0}};
#undef N
// In emo::Mood order; NEUTRAL is silent.
const Note *const MOOD_SOUND[] = {nullptr, S_HAPPY, S_SAD, S_ANGRY, S_SURPRISED, S_SLEEPY, S_LOVE, S_SUSPICIOUS, S_DIZZY};

// ---- state shared with the sample interrupt -------------------------------------

static portMUX_TYPE mux = portMUX_INITIALIZER_UNLOCKED;
static uint8_t ring[RING];
static volatile uint16_t head = 0, tail = 0, underruns = 0;
static volatile uint16_t dry = 0;        // empty-buffer samples not yet known to be a real gap
static volatile bool playing = false, feeding = false;
static volatile int16_t last = 0;            // the last streamed sample (held through a gap)
static volatile uint8_t peak = 0;
static volatile uint16_t bias = 0;           // 0 when quiet, ramps to 512 (mid PWM) while sounding
static int16_t ULAW[256];                    // mu-law code -> 16-bit sample
static volatile uint8_t hist[256];           // the last 256 samples played: the screen show's spectrum
static volatile uint8_t histPos = 0;

static const Note *volatile song = nullptr;   // current chirp
static volatile uint16_t left = 0, done = 0;  // samples left / done in this note
static volatile uint32_t acc = 0, inc = 0;    // phase accumulator, 16.16-ish
static volatile int32_t dinc = 0;
static volatile uint8_t wave = REST, vol = 0;

static volatile bool streaming = false;   // read by the sample interrupt
static bool gotData = false;
static uint16_t outstanding = 0;
static uint16_t rxSinceCredit = 0;
static uint32_t lastAudio = 0;

// Text riding inside a stream (lyrics): an audio byte is never 0, so 0x00 starts a
// record "0x00 kind len text". Each record is stamped with the number of samples
// received before it and handed out when the speaker reaches that sample, so a
// lyric line shows exactly when it is sung, however much audio is buffered.
struct Cue { uint32_t at; char kind; char text[64]; };
static Cue cues[8];
static uint8_t cueHead = 0, cueTail = 0;
static uint32_t fed = 0;                    // samples received in this stream
static volatile uint32_t played = 0;        // samples played from it
static uint8_t recState = 0, recKind = 0, recLeft = 0, recLen = 0;
static char recBuf[64];

// Load the next note of the current chirp (interrupt context or inside the lock).
static void nextNote() {
  const Note n = *song;
  if (n.ms == 0) { song = nullptr; return; }
  song = song + 1;
  left = (uint32_t)n.ms * RATE / 1000; done = 0;
  wave = n.wave; vol = n.vol;
  inc = (uint32_t)n.f0 * 1049UL;               // 2^24 / 16000 per Hz
  dinc = ((int32_t)n.f1 - (int32_t)n.f0) * 1049L / (int32_t)(left ? left : 1);
}

static inline uint8_t synth() {
  if (!left) { if (song) nextNote(); if (!left) return 128; }
  left--; done++;
  acc += inc; inc += dinc;
  if (wave == REST) return 128;
  uint8_t ph = acc >> 16;
  int16_t v = wave == SQUARE ? (ph < 128 ? 127 : -127) : (ph < 128 ? (int16_t)ph * 2 - 128 : 383 - (int16_t)ph * 2);
  uint8_t env = done < 64 ? done * 4 : left < 128 ? left * 2 : 255;   // soft attack and release, no clicks
  return 128 + (int8_t)(((v * env) >> 8) * vol >> 8);
}

// The next 16 kHz sample (stream, held level or chirp), with the bookkeeping the rest of the
// firmware reads: hist (screen spectrum), peak (talking eyes), played (lyrics), bias.
static inline int16_t IRAM_ATTR nextSample() {
  int16_t v;
  if (playing) {
    uint16_t t = tail;
    if (head != t) { v = ULAW[ring[t]]; tail = t + 1 == RING ? 0 : t + 1; last = v; played++; }
    else { v = last; if (feeding) dry++; }   // hold the level: a jump would click
  } else {
    v = ((int16_t)synth() - 128) << 8;
  }
  hist[histPos++] = (uint8_t)((v >> 8) + 128);
  uint8_t d = (v < 0 ? -v : v) >> 8;
  if (d > peak) peak = d;
  // rest at 0 V in silence (no DC through a speaker wired straight to the pin),
  // ramp to the midpoint (512 of 1023) over 16 ms around a sound so there is no click
  if (playing || streaming || song || left) { if (bias < 512) bias += 2; }
  else if (bias) bias -= 2;
  return v;
}

// ---- the output stage: MCPWM, a smoothed value on every period ----------------------------
//
// Why MCPWM and not LEDC: LEDC treats every duty change as a little fade with a busy bit
// that clears somewhere after the next period starts (measured: 20-50% of per-period writes
// found it busy, even locked to its own overflow interrupt), and its period is not exactly
// 1024 ticks, so a separate timer slides across it ~170 times a second. MCPWM is made for
// this: the compare value is double-buffered and taken at every period start (TEZ), and the
// period-start interrupt is the sample clock, so every write lands in its own period.
// 80 MHz / 1024 = 78.125 kHz, 10 bits. The 16 kHz samples go 16 -> 32 -> 64 kHz through two
// half-band filters, then straight lines between the 64 kHz points, one value per period.
static const int16_t HB12[6] = {20556, -6079, 2825, -1310, 501, -109};   // half-band, Q15
static const int16_t HB4[2] = {18774, -2390};
static int16_t dl16[12], dl32[4];             // newest last; the midpoints sit between the middle two
static int16_t mid32 = 0, mid64 = 0, segA = 0, segB = 0, raw = 0;
static bool odd32 = false, odd64 = false;
static uint32_t phase = 0;                    // fraction of the way from segA to segB, 0.32
const uint32_t STEP = 3518437209UL;           // 64000 / 78125 * 2^32: 64 kHz points per period
const uint32_t PERIOD = 1024;                 // ticks of 80 MHz: 78.125 kHz
static volatile bool smooth = true;           // false: a plain 16 kHz staircase (for an A/B)
static mcpwm_timer_handle_t pwmTimer = nullptr;
static mcpwm_cmpr_handle_t pwmCmp = nullptr;
static volatile uint32_t isrCycles = 0, isrMax = 0, isrCount = 0;
static volatile esp_err_t pwmErr = ESP_OK;

static inline int16_t clamp16(int32_t a) { return a > 32767 ? 32767 : a < -32768 ? -32768 : a; }

static inline int16_t IRAM_ATTR next32() {    // 16 -> 32 kHz: a sample, then the midpoint after it
  odd32 = !odd32;
  if (!odd32) return mid32;
  raw = nextSample();
  memmove(dl16, dl16 + 1, sizeof dl16 - sizeof dl16[0]);
  dl16[11] = raw;
  int32_t a = 0;                              // worst case 2.04e9: fits
  for (int j = 0; j < 6; j++) a += (int32_t)HB12[j] * ((int32_t)dl16[5 - j] + dl16[6 + j]);
  mid32 = clamp16(a >> 15);
  return dl16[5];
}

static inline int16_t IRAM_ATTR next64() {    // 32 -> 64 kHz, the same way
  odd64 = !odd64;
  if (!odd64) return mid64;
  dl32[0] = dl32[1]; dl32[1] = dl32[2]; dl32[2] = dl32[3]; dl32[3] = next32();
  int32_t a = (int32_t)HB4[0] * ((int32_t)dl32[1] + dl32[2]) + (int32_t)HB4[1] * ((int32_t)dl32[0] + dl32[3]);
  mid64 = clamp16(a >> 15);
  return dl32[1];
}

// Every period start: work out the value for the NEXT period and leave it in the shadow
// register, which the hardware takes at the next period start. No race, no busy bit.
static bool IRAM_ATTR onPeriodStart(mcpwm_timer_handle_t, const mcpwm_timer_event_data_t *, void *) {
  uint32_t c0 = esp_cpu_get_cycle_count();
  portENTER_CRITICAL_ISR(&mux);
  uint32_t was = phase;
  phase += STEP;
  if (phase < was) { segA = segB; segB = next64(); }
  int32_t s = smooth ? segA + (((int32_t)(segB - segA) * (int32_t)(phase >> 18)) >> 14) : raw;
  int32_t out = (s >> 6) + (int32_t)bias;
  portEXIT_CRITICAL_ISR(&mux);
  mcpwm_comparator_set_compare_value(pwmCmp, out < 0 ? 0 : out > 1023 ? 1023 : out);
  uint32_t dc = esp_cpu_get_cycle_count() - c0;
  isrCycles += dc;
  isrCount++;
  if (dc > isrMax) isrMax = dc;
  return false;
}

static volatile bool pwmReady = false;
static void pwmTask(void *) {                 // an interrupt belongs to the core that sets it up: core 0
  esp_err_t e = ESP_OK;
  mcpwm_timer_config_t tc = {};
  tc.group_id = 0;
  tc.clk_src = MCPWM_TIMER_CLK_SRC_DEFAULT;
  tc.resolution_hz = 80000000;
  tc.count_mode = MCPWM_TIMER_COUNT_MODE_UP;
  tc.period_ticks = PERIOD;
  if (e == ESP_OK) e = mcpwm_new_timer(&tc, &pwmTimer);
  mcpwm_oper_handle_t oper = nullptr;
  mcpwm_operator_config_t oc = {};
  oc.group_id = 0;
  if (e == ESP_OK) e = mcpwm_new_operator(&oc, &oper);
  if (e == ESP_OK) e = mcpwm_operator_connect_timer(oper, pwmTimer);
  mcpwm_comparator_config_t cc = {};
  cc.flags.update_cmp_on_tez = true;          // double-buffered: taken at each period start
  if (e == ESP_OK) e = mcpwm_new_comparator(oper, &cc, &pwmCmp);
  mcpwm_gen_handle_t gen = nullptr;
  mcpwm_generator_config_t gc = {};
  gc.gen_gpio_num = SPEAKER_PIN;
  if (e == ESP_OK) e = mcpwm_new_generator(oper, &gc, &gen);
  if (e == ESP_OK) e = mcpwm_comparator_set_compare_value(pwmCmp, 0);   // quiet = 0 V
  if (e == ESP_OK) e = mcpwm_generator_set_action_on_timer_event(gen,
      MCPWM_GEN_TIMER_EVENT_ACTION(MCPWM_TIMER_DIRECTION_UP, MCPWM_TIMER_EVENT_EMPTY, MCPWM_GEN_ACTION_HIGH));
  if (e == ESP_OK) e = mcpwm_generator_set_action_on_compare_event(gen,
      MCPWM_GEN_COMPARE_EVENT_ACTION(MCPWM_TIMER_DIRECTION_UP, pwmCmp, MCPWM_GEN_ACTION_LOW));
  mcpwm_timer_event_callbacks_t cbs = {};
  cbs.on_empty = onPeriodStart;
  if (e == ESP_OK) e = mcpwm_timer_register_event_callbacks(pwmTimer, &cbs, nullptr);
  if (e == ESP_OK) e = mcpwm_timer_enable(pwmTimer);
  if (e == ESP_OK) e = mcpwm_timer_start_stop(pwmTimer, MCPWM_TIMER_START_NO_STOP);
  pwmErr = e;
  pwmReady = true;
  vTaskDelete(nullptr);
}

static void begin() {
  for (int i = 0; i < 256; i++) {            // G.711 mu-law decoding
    uint8_t u = ~i;
    int t = (((u & 0x0F) << 3) + 0x84) << ((u & 0x70) >> 4);
    ULAW[i] = (u & 0x80) ? 0x84 - t : t - 0x84;
  }
  xTaskCreatePinnedToCore(pwmTask, "audio", 4096, nullptr, configMAX_PRIORITIES - 1, nullptr, 0);
  while (!pwmReady) delay(1);
  gpio_set_drive_capability((gpio_num_t)SPEAKER_PIN, GPIO_DRIVE_CAP_3);  // strongest drive for a bare speaker
  if (pwmErr != ESP_OK) Serial.printf("audio: MCPWM failed (%s): no sound\n", esp_err_to_name(pwmErr));
}

static void setSmooth(bool on) { smooth = on; }
static bool isSmooth() { return smooth; }
// "audio: smooth on, 78125 values/s, interrupt 2.1 us (16% of core 0), max 4.0 us"
static void printStats() {
  static uint32_t since = 0;
  portENTER_CRITICAL(&mux);
  uint32_t cyc = isrCycles, n = isrCount, mx = isrMax;
  isrCycles = isrCount = isrMax = 0;
  portEXIT_CRITICAL(&mux);
  uint32_t now = millis(), ms = now - since;
  since = now;
  float mhz = getCpuFrequencyMhz(), avg = n ? cyc / (float)n / mhz : 0;
  Serial.printf("audio: smooth %s, %.0f values/s, interrupt %.2f us (%.0f%% of core 0), max %.2f us%s\n",
                smooth ? "on" : "off", ms ? n * 1000.0f / ms : 0.f, avg, avg * 78125 / 1e4, mx / mhz,
                pwmErr == ESP_OK ? "" : "  MCPWM FAILED");
}

// Play a chirp (ignored while speech is streaming).
static void play(const Note *n) {
  if (!MASOUD_CHIRPS || streaming || !n) return;
  portENTER_CRITICAL(&mux); song = n; left = 0; portEXIT_CRITICAL(&mux);
}
static void playMood(uint8_t mood) { if (mood < sizeof MOOD_SOUND / sizeof MOOD_SOUND[0]) play(MOOD_SOUND[mood]); }
static void hello() { play(S_HELLO); }
// Plays even with chirps off: it is how you check the speaker is wired.
static void testTone() { if (streaming) return; portENTER_CRITICAL(&mux); song = S_TEST; left = 0; portEXIT_CRITICAL(&mux); }

// Loudest sample since the last call, 0..128 (drives the talking eyes).
static uint8_t takePeak() { portENTER_CRITICAL(&mux); uint8_t p = peak; peak = 0; portEXIT_CRITICAL(&mux); return p; }
static bool talking() { return playing; }
// Anything coming out of the speaker right now (speech, music or a chirp)?
static bool sounding() { return playing || song || left; }
// The last n (<= 256) samples played, oldest first, 128 = silence.
static void snapshot(uint8_t *out, uint16_t n) {
  portENTER_CRITICAL(&mux);
  uint8_t p = histPos - n;
  for (uint16_t i = 0; i < n; i++) out[i] = hist[(uint8_t)(p + i)];
  portEXIT_CRITICAL(&mux);
}
static bool isStreaming() { return streaming; }

static void beginStream() {
  portENTER_CRITICAL(&mux); head = tail = 0; song = nullptr; left = 0; dry = 0; underruns = 0; played = 0; portEXIT_CRITICAL(&mux);
  fed = 0; recState = 0; cueHead = cueTail = 0;
  outstanding = 0; rxSinceCredit = 0;
  streaming = true; gotData = false; playing = false; feeding = false;
  lastAudio = millis();
  Serial.println(F("OK:START"));
}

static void endStream() {
  streaming = false; playing = false; feeding = false;
  portENTER_CRITICAL(&mux); head = tail = 0; portEXIT_CRITICAL(&mux);
  Serial.print(F("OK:IDLE:"));
  Serial.println(underruns);
}

static void record(uint8_t b) {
  if (recState == 1) { recKind = b; recState = 2; return; }
  if (recState == 2) { recLeft = b; recLen = 0; recState = 3; if (b) return; }
  else { if (recLen < sizeof recBuf - 1) recBuf[recLen++] = (char)b; if (--recLeft) return; }
  recBuf[recLen] = 0;
  recState = 0;
  Cue &c = cues[cueHead];
  c.at = fed; c.kind = (char)recKind;
  memcpy(c.text, recBuf, recLen + 1);
  cueHead = (cueHead + 1) & 7;
  if (cueHead == cueTail) cueTail = (cueTail + 1) & 7;   // full: the oldest goes
}

// The next text record whose moment has come (false if none yet).
static bool takeCue(char &kind, char *text) {
  if (cueTail == cueHead || (int32_t)(played - cues[cueTail].at) < 0) return false;
  kind = cues[cueTail].kind;
  strcpy(text, cues[cueTail].text);
  cueTail = (cueTail + 1) & 7;
  return true;
}

// Move received speech into the ring and hand out credits. Call it often:
// the face renderer calls it between rows.
static void pump() {
  if (!streaming) return;
  uint16_t t, h = head;
  portENTER_CRITICAL(&mux); t = tail; portEXIT_CRITICAL(&mux);
  int n = Serial.available();
  if (n > 0) {
    while (n-- > 0) {
      uint8_t b = (uint8_t)Serial.read();
      rxSinceCredit++;                                // every byte counts for the credits, text too
      if (recState) { record(b); continue; }
      if (b == 0) { recState = 1; continue; }         // a text record starts
      uint16_t next = h + 1 == RING ? 0 : h + 1;
      if (next == t) continue;                        // full; credits make this impossible
      ring[h] = b;
      h = next;
      fed++;
    }
    // dry samples followed by more audio were a real gap; the drain after
    // the last chunk is not, so it never gets counted
    portENTER_CRITICAL(&mux); head = h; underruns += dry; dry = 0; portEXIT_CRITICAL(&mux);
    lastAudio = millis();
    gotData = true;
  }
  while (rxSinceCredit >= CHUNK && outstanding > 0) { rxSinceCredit -= CHUNK; outstanding--; }
  uint16_t used = h >= t ? h - t : RING - t + h;
  uint16_t room = RING - 1 - used;
  while (room >= (uint16_t)(outstanding + 1) * CHUNK) { Serial.write(CREDIT); outstanding++; }
  feeding = gotData && millis() - lastAudio < 50;
  if (!playing && (used >= PREBUFFER || (gotData && millis() - lastAudio > 100))) playing = true;
  if (used == 0 && millis() - lastAudio > (gotData ? IDLE_MS : GRACE_MS)) endStream();
}

}  // namespace audio
