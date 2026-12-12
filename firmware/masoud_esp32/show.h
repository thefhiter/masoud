// Masoud's screen show: demoscene-style effects that dance to whatever he plays.
// 'v' on Serial starts it, 'f' brings his face back, 0x02 <text> '\n' sets the song title.
//
// Ten scenes in a loop, each one reacting to the music: the samples he just
// played (masoud_audio.h keeps the last 256) go through a 128-point FFT for a
// 16-band spectrum, and a jump in low-band energy is a beat. With nothing
// playing, a 116 BPM pulse stands in, so the show never stands still.
//
//   title    MASOUD drops in, a beating heart, the song title on a wave
//   plasma   four sine fields through a palette in his brand colors
//   daisy    "loves me, loves me not": a petal falls on every other beat
//   tunnel   a textured tunnel that speeds up with the music
//   eq       16 spectrum bars with falling peak caps and a reflection
//   face     his own eyes dancing over a dark tunnel, heart eyes first
//   stars    a warp starfield with trails, faster when it gets loud
//   hearts   a big beating heart and heart bursts on the beat
//   matrix   code rain in his eye cyan
//   scroller the classic sine scroller over copper bars
//
// Everything is drawn into a 160x128 RGB565 frame buffer (40 KB) that the
// sketch pushes to the panel; three 20 KB lookup tables serve the tunnel,
// the plasma and the radial effects.
#pragma once
#ifdef SHOW_PREVIEW                 // tools/show_preview.cpp: the same scenes on a PC
#include "show_preview_stubs.h"
#else
#include <Arduino.h>
#include "masoud_audio.h"
#endif
#include <math.h>
#include "emo_face.h"
#include "show_font.h"
#include "ink_font.h"

namespace show {

const int16_t W = 160, H = 128, CX = 80, CY = 64;
const int N = W * H;

constexpr uint16_t rgb(int r, int g, int b) {
  return (uint16_t)((((r < 0 ? 0 : r > 255 ? 255 : r) & 0xF8) << 8) |
                    (((g < 0 ? 0 : g > 255 ? 255 : g) & 0xFC) << 3) |
                    ((b < 0 ? 0 : b > 255 ? 255 : b) >> 3));
}
const uint16_t NIGHT = rgb(10, 14, 23), YELLOW = rgb(255, 198, 26), CYAN = rgb(0, 215, 255),
               HARISSA = rgb(255, 74, 46), LIME = rgb(244, 245, 241), PINK = rgb(255, 90, 150),
               STEEL = rgb(76, 85, 102), WHITE = 0xFFFF, BLACK = 0;

static uint16_t *fb = nullptr;
static uint8_t *tAng = nullptr, *tDep = nullptr, *tRad = nullptr;
static int8_t SIN[256];
static uint16_t pal[256];
static char title[40] = "LOVE ME NOT";
static float DT = 0.03f, T = 0;
// Lyrics (karaoke): cues ride inside the music stream (masoud_audio.h) and land here
// the moment they are sung: 'L' a new line, 'W' words sung so far, 'C' clear, 'T' title.
static char lyric[64] = "";
static uint8_t sung = 255;            // 255: no word timing, the whole line in one color
static float lyricAge = 0;
static bool lyricsMode = false;       // lyrics came in: scenes keep the bottom of the screen free
static void setTitle(const char *s);

// ---- small helpers ------------------------------------------------------------

static uint32_t rngState = 0x9E3779B9;
static inline uint32_t rnd() { rngState ^= rngState << 13; rngState ^= rngState >> 17; rngState ^= rngState << 5; return rngState; }
static inline float frand(float a, float b) { return a + (b - a) * (rnd() & 0xFFFF) / 65535.0f; }

static inline void unpack(uint16_t c, int &r, int &g, int &b) { r = (c >> 8) & 0xF8; g = (c >> 3) & 0xFC; b = (c << 3) & 0xF8; }
static inline uint16_t scale(uint16_t c, int k) {            // k: 0..256
  int r, g, b; unpack(c, r, g, b);
  return rgb(r * k >> 8, g * k >> 8, b * k >> 8);
}
static inline uint16_t mix(uint16_t a, uint16_t c, int t) {  // t: 0 = a .. 256 = c
  int r1, g1, b1, r2, g2, b2; unpack(a, r1, g1, b1); unpack(c, r2, g2, b2);
  return rgb(r1 + ((r2 - r1) * t >> 8), g1 + ((g2 - g1) * t >> 8), b1 + ((b2 - b1) * t >> 8));
}
static uint16_t hue(int h) {                                   // 0..255 around the color wheel
  h &= 255;
  int s = h / 43, f = (h - s * 43) * 6;
  switch (s) {
    case 0: return rgb(255, f, 0);
    case 1: return rgb(255 - f, 255, 0);
    case 2: return rgb(0, 255, f);
    case 3: return rgb(0, 255 - f, 255);
    case 4: return rgb(f, 0, 255);
    default: return rgb(255, 0, 255 - f);
  }
}
static inline void put(int x, int y, uint16_t c) { if ((unsigned)x < (unsigned)W && (unsigned)y < (unsigned)H) fb[y * W + x] = c; }
static void rect(int x, int y, int w, int h, uint16_t c) {
  if (x < 0) { w += x; x = 0; }
  if (y < 0) { h += y; y = 0; }
  if (x + w > W) w = W - x;
  if (y + h > H) h = H - y;
  for (int j = 0; j < h; j++) { uint16_t *p = fb + (y + j) * W + x; for (int i = 0; i < w; i++) p[i] = c; }
}
static void fill(uint16_t c) { for (int i = 0; i < N; i++) fb[i] = c; }
static void gradient(uint16_t top, uint16_t bottom) { for (int y = 0; y < H; y++) rect(0, y, W, 1, mix(top, bottom, y * 256 / H)); }
static void fade(int k) { for (int i = 0; i < N; i++) if (fb[i]) fb[i] = scale(fb[i], k); }   // trails
static void disc(int cx, int cy, int r, uint16_t c) {
  for (int y = -r; y <= r; y++) for (int x = -r; x <= r; x++) if (x * x + y * y <= r * r) put(cx + x, cy + y, c);
}
static void line(int x0, int y0, int x1, int y1, uint16_t c) {
  int dx = abs(x1 - x0), sx = x0 < x1 ? 1 : -1, dy = -abs(y1 - y0), sy = y0 < y1 ? 1 : -1, e = dx + dy;
  for (int n = 0; n < 400; n++) {
    put(x0, y0, c);
    if (x0 == x1 && y0 == y1) break;
    int e2 = 2 * e;
    if (e2 >= dy) { e += dy; x0 += sx; }
    if (e2 <= dx) { e += dx; y0 += sy; }
  }
}
// The classic heart curve (x^2 + y^2 - 1)^3 - x^2 y^3 <= 0, s = half width in pixels.
static void heart(int cx, int cy, float s, uint16_t col) {
  if (s < 1) return;
  int r = (int)(s * 1.3f) + 1;
  for (int y = cy - r; y <= cy + r; y++)
    for (int x = cx - r; x <= cx + r; x++) {
      float u = (x - cx) / s, v = -(y - cy) / s + 0.2f;
      float a = u * u + v * v - 1;
      if (a * a * a - u * u * v * v * v <= 0) {
        float hx = u + 0.42f, hy = v - 0.5f;           // a glint on the upper left lobe
        put(x, y, hx * hx + hy * hy < 0.05f ? mix(col, WHITE, 190) : col);
      }
    }
}
static const uint8_t MINI_HEART[6] = {0x36, 0x7F, 0x7F, 0x3E, 0x1C, 0x08};   // 7 x 6
static void miniHeart(int x, int y, uint16_t c) {
  for (int j = 0; j < 6; j++) for (int i = 0; i < 7; i++) if (MINI_HEART[j] >> (6 - i) & 1) put(x + i - 3, y + j - 3, c);
}

// ---- text -------------------------------------------------------------------------

static const showfont::Glyph &glyph(char c) { if (c < 32 || c > 126) c = '?'; return showfont::GLYPHS[c - 32]; }
static int textW(const char *s, int sc) { int w = 0; for (; *s; s++) w += glyph(*s).advance; return w * sc; }
// wave: pixels of sine bob (by screen x, so the wave stays put while text scrolls); rainbow: color by x.
static void text(const char *s, int x, int y, int sc, uint16_t col, float wave = 0, float phase = 0, bool rainbow = false) {
  for (; *s; s++) {
    const showfont::Glyph &g = glyph(*s);
    if (x > W) return;
    if (x + g.advance * sc >= 0)
      for (int i = 0; i < g.width; i++) {
        int px = x + i * sc;
        if (px + sc < 0 || px >= W) continue;
        int yo = wave ? (int)(sinf(phase + px * 0.05f) * wave) : 0;
        uint16_t c = rainbow ? hue(px * 2 + (int)(T * 90)) : col;
        uint16_t bits = showfont::COLS[g.start + i];
        for (int r = 0; bits; r++, bits >>= 1) if (bits & 1) rect(px, y + yo + r * sc, sc, sc, c);
      }
    x += g.advance * sc;
  }
}
static void textShadow(const char *s, int x, int y, int sc, uint16_t col, uint16_t shadow, float wave = 0, float phase = 0, bool rainbow = false) {
  text(s, x + sc, y + sc, sc, shadow, wave, phase);
  text(s, x, y, sc, col, wave, phase, rainbow);
}
// Centered when it fits, else scrolling right to left.
static int fitX(const char *s, int sc, float t, float speed = 45) {
  int w = textW(s, sc);
  return w <= W - 4 ? (W - w) / 2 : W - (int)fmodf(t * speed, (float)(w + W));
}

// ---- listening: spectrum and beats --------------------------------------------------

struct Feat { float level = 0, beatEnv = 0, bands[16] = {0}; bool beat = false, live = false; uint32_t beats = 0; };
static Feat F;
static float re[128], im[128], hann[128], cosT[64], sinT[64], bandRaw[16];
static uint8_t edge[17];
static float bandMax = 0.05f, fluxAvg = 0;
static uint32_t lastBeatMs = 0, synthNext = 0;

static void fft128() {
  for (int i = 1, j = 0; i < 128; i++) {
    int bit = 64;
    for (; j & bit; bit >>= 1) j ^= bit;
    j ^= bit;
    if (i < j) { float t = re[i]; re[i] = re[j]; re[j] = t; t = im[i]; im[i] = im[j]; im[j] = t; }
  }
  for (int len = 2; len <= 128; len <<= 1) {
    int half = len / 2, step = 128 / len;
    for (int i = 0; i < 128; i += len)
      for (int k = 0; k < half; k++) {
        float wr = cosT[k * step], wi = -sinT[k * step];
        int a = i + k, b = a + half;
        float xr = re[b] * wr - im[b] * wi, xi = re[b] * wi + im[b] * wr;
        re[b] = re[a] - xr; im[b] = im[a] - xi;
        re[a] += xr; im[a] += xi;
      }
  }
}

static void analyze() {
  uint32_t now = millis();
  F.beat = false;
  F.live = audio::sounding();
  if (F.live) {
    uint8_t s[128];
    audio::snapshot(s, 128);
    float sum2 = 0;
    for (int i = 0; i < 128; i++) { float v = (s[i] - 128) / 128.0f; sum2 += v * v; re[i] = v * hann[i]; im[i] = 0; }
    fft128();
    float lvl = sqrtf(sum2 / 128) * 3.0f;
    if (lvl > 1) lvl = 1;
    F.level += (lvl - F.level) * (lvl > F.level ? 0.5f : 0.15f);
    float mx = 0, low = 0;
    for (int b = 0; b < 16; b++) {
      float e = 0;
      for (int k = edge[b]; k < edge[b + 1]; k++) e += sqrtf(re[k] * re[k] + im[k] * im[k]);
      e /= edge[b + 1] - edge[b];
      bandRaw[b] = e;
      if (e > mx) mx = e;
      if (b < 5) low += e;
    }
    bandMax = fmaxf(mx, bandMax * (1 - DT * 0.4f));
    if (bandMax < 0.05f) bandMax = 0.05f;
    for (int b = 0; b < 16; b++) {
      float v = sqrtf(bandRaw[b] / bandMax);
      F.bands[b] += (v - F.bands[b]) * (v > F.bands[b] ? 0.6f : 0.18f);
    }
    float flux = low + sqrtf(sum2 / 128) * 4;
    if (flux > fluxAvg * 1.4f && flux > 0.15f && now - lastBeatMs > 260) F.beat = true;
    fluxAvg += (flux - fluxAvg) * 0.1f;
    synthNext = now + 600;
  } else {                       // nothing playing: a 116 BPM pulse keeps him dancing
    if ((int32_t)(now - synthNext) >= 0) { F.beat = true; synthNext = now + 517; }
    float ph = 1 - (synthNext - now) / 517.0f;
    F.level += ((0.2f + 0.3f * (1 - ph)) - F.level) * 0.3f;
    for (int b = 0; b < 16; b++) {
      float v = 0.25f + 0.2f * sinf(now * 0.003f + b * 0.8f) + 0.45f * F.beatEnv * (1 - b / 20.0f);
      F.bands[b] += (v - F.bands[b]) * 0.3f;
    }
  }
  if (F.beat) { F.beatEnv = 1; F.beats++; lastBeatMs = now; }
  else F.beatEnv *= expf(-DT * 6);
}

// ---- the scenes ---------------------------------------------------------------------

enum Scene : uint8_t { TITLE, PLASMA, DAISY, TUNNEL, EQ, FACE, STARS, HEARTS, MATRIX, SCROLLER, SCENES };
static const float LEN[SCENES] = {6, 9, 21, 9, 12, 14, 8, 10, 8, 12};
static uint8_t scene = TITLE;
static float sceneT = 0;
static bool ready = false;

struct Part { float x, y, vx, vy, life; uint16_t col; };
static Part parts[48];
static void burst(int n, float x, float y, float speed) {
  static const uint16_t cols[] = {PINK, HARISSA, YELLOW, LIME, CYAN};
  for (auto &p : parts) {
    if (n <= 0) break;
    if (p.life > 0) continue;
    float a = frand(0, 6.2832f), s = speed * frand(0.4f, 1.0f);
    p = {x, y, cosf(a) * s, sinf(a) * s - speed * 0.3f, frand(1.2f, 1.9f), cols[rnd() % 5]};
    n--;
  }
}
static void particles() {
  for (auto &p : parts) {
    if (p.life <= 0) continue;
    p.vy += 90 * DT; p.x += p.vx * DT; p.y += p.vy * DT; p.life -= DT;
    miniHeart((int)p.x, (int)p.y, scale(p.col, p.life > 1 ? 256 : (int)(p.life * 256)));
  }
}

static void fxTitle(float t) {
  gradient(NIGHT, rgb(48, 12, 64));
  for (int i = 0; i < 40; i++) {                      // twinkling stars
    uint32_t h = (i + 1) * 2654435761u;
    int b = 128 + (int)(127 * sinf(T * 2.3f + i));
    put(h % W, (h >> 8) % 90, scale(LIME, b));
  }
  float drop = t < 0.7f ? 1 - t / 0.7f : 0;
  int y0 = 10 - (int)(drop * drop * 70);
  const char *m = "MASOUD";
  int x = (W - textW(m, 2)) / 2;
  int g = F.beatEnv > 0.5f ? (int)(F.beatEnv * 4) : 0;
  text(m, x + 2, y0 + 2, 2, rgb(90, 40, 0));
  if (g) { text(m, x - g, y0, 2, CYAN); text(m, x + g, y0, 2, HARISSA); }
  text(m, x, y0, 2, YELLOW);
  if (t > 0.8f) heart(CX, 66, 17 * fminf(1, (t - 0.8f) * 3) * (1 + 0.22f * F.beatEnv), PINK);
  if (t > 1.4f && !lyricsMode) textShadow(title, fitX(title, 1, t), 100, 1, LIME, rgb(80, 0, 40), 3, T * 4);
}

static void fxPlasma(float) {
  uint8_t a = T * 40, b = T * -27, c = T * 19, d = T * 33;
  int shift = (int)(T * 30) + (int)(F.beatEnv * 40), boost = (int)(F.beatEnv * 80);
  for (int y = 0, i = 0; y < H; y++)
    for (int x = 0; x < W; x++, i++) {
      int v = SIN[(uint8_t)(x * 3 + a)] + SIN[(uint8_t)(y * 4 + b)] + SIN[(uint8_t)((x + y) * 2 + c)] + SIN[(uint8_t)(tRad[i] * 2 + d)];
      uint16_t col = pal[(uint8_t)((v >> 2) + shift)];
      fb[i] = boost ? mix(col, WHITE, boost) : col;
    }
  if (!lyricsMode) textShadow("MASOUD OS", 4, H - 16, 1, LIME, NIGHT);
}

static float tunMove = 0, tunRot = 0;
static void fxTunnel(float) {
  tunMove += DT * (35 + F.level * 110 + F.beatEnv * 160);
  tunRot += DT * (18 + F.beatEnv * 70);
  uint8_t mv = (uint8_t)(int)tunMove, rt = (uint8_t)(int)tunRot;
  const uint16_t deep = rgb(22, 30, 70);
  for (int i = 0; i < N; i++) {
    uint8_t u = tAng[i] + rt, v = tDep[i] + mv;
    uint16_t c = ((u >> 5) ^ (v >> 5)) & 1 ? CYAN : deep;
    if ((v & 63) < 5) c = YELLOW;
    int k = tRad[i] * 3;
    fb[i] = k >= 256 ? c : scale(c, k);
  }
}

static float peaks[16];
static void fxEq(float t) {
  gradient(NIGHT, rgb(26, 10, 46));
  const int base = 104;
  for (int b = 0; b < 16; b++) {
    int x = b * 10 + 1, h = (int)(F.bands[b] * 80);
    if (h > 80) h = 80;
    if (peaks[b] < h) peaks[b] = h; else peaks[b] -= DT * 40;
    for (int j = 0; j < h; j++) {
      uint16_t c = j < 40 ? mix(CYAN, YELLOW, j * 256 / 40) : mix(YELLOW, HARISSA, (j - 40) * 256 / 40);
      rect(x, base - 1 - j, 8, 1, c);
      if (j < h / 3 && j < 22) rect(x, base + 1 + j, 8, 1, scale(c, 80 - j * 3));
    }
    rect(x, base - 3 - (int)peaks[b], 8, 2, WHITE);
  }
  textShadow(title, fitX(title, 1, t), 3, 1, mix(LIME, YELLOW, (int)(F.beatEnv * 256)), NIGHT);
}

// "Loves me, loves me not": 13 petals, so the last one is always "loves me".
struct Petal { float ang, x, y, vx, vy; bool on; };
const int PETALS = 13;
static Petal petals[PETALS];
static int plucked = 0;
static float endT = -1, lastPluck = 0;
static void daisyReset(float t) {
  for (int i = 0; i < PETALS; i++) petals[i] = {i * 6.2832f / PETALS, 0, 0, 0, 0, true};
  plucked = 0; endT = -1; lastPluck = t;
}
static void petal(float cx, float cy, float ang, uint16_t col) {
  float c = cosf(ang), s = sinf(ang);
  for (int y = (int)cy - 12; y <= (int)cy + 12; y++)
    for (int x = (int)cx - 12; x <= (int)cx + 12; x++) {
      float dx = x - cx, dy = y - cy, u = (dx * c + dy * s) / 11.0f, v = (-dx * s + dy * c) / 4.6f, q = u * u + v * v;
      if (q <= 1) put(x, y, q > 0.65f ? mix(col, PINK, 60) : col);
    }
}
static void fxDaisy(float t) {
  gradient(rgb(8, 12, 32), rgb(34, 64, 96));
  const int fx = 80, fy = 50;
  const uint16_t green = rgb(60, 170, 80);
  rect(fx - 1, fy, 3, H - fy, green);
  petal(fx - 11, 98, 2.7f, green);
  petal(fx + 11, 88, 0.45f, green);
  if (endT < 0 && t > 1.2f && F.beat && t - lastPluck > 0.85f) {
    Petal &p = petals[plucked];
    p.on = false;
    p.x = fx + cosf(p.ang) * 15; p.y = fy + sinf(p.ang) * 15;
    p.vx = cosf(p.ang) * 45 + frand(-20, 20); p.vy = sinf(p.ang) * 45 - 35;
    lastPluck = t;
    if (++plucked == PETALS) { endT = t; burst(24, fx, fy, 110); }
  }
  float sway = sinf(T * 2) * 0.08f;
  for (auto &p : petals) {
    if (p.on) { petal(fx + cosf(p.ang + sway) * 15, fy + sinf(p.ang + sway) * 15, p.ang + sway, LIME); continue; }
    p.vy += 160 * DT; p.x += p.vx * DT; p.y += p.vy * DT; p.ang += DT * 4;
    if (p.y < H + 14) petal(p.x, p.y, p.ang, LIME);
  }
  disc(fx, fy, 8 + (int)(F.beatEnv * 2), YELLOW);
  for (int i = 0; i < 6; i++) put(fx - 3 + (i * 5) % 7, fy - 3 + (i * 3) % 7, rgb(190, 120, 0));
  if (endT >= 0) {
    float e = t - endT;
    heart(fx, fy, fminf(26, 8 + e * 30) * (1 + 0.15f * F.beatEnv), PINK);
    if (F.beat) burst(8, fx, fy, 90);
    if (e > 3.6f) daisyReset(t);
  }
  particles();
  const char *ph = plucked == 0 ? "loves me... ?" : endT >= 0 ? "LOVES ME!" : plucked % 2 ? "LOVES ME" : "LOVES ME NOT";
  bool me = plucked % 2 == 1;
  textShadow(ph, (W - textW(ph, 1)) / 2, lyricsMode ? 4 : 108, 1, plucked == 0 ? LIME : me ? PINK : rgb(150, 160, 180), NIGHT);
}

// The sketch's own face, drawn into the frame buffer; black is see-through.
struct FbSink {
  int16_t x0 = 0, x1 = 0, x = 0, y = 0, dx = 0, dy = 0;
  void window(int16_t a, int16_t b, int16_t c, int16_t) { x0 = a; x1 = c; x = a; y = b; }
  void row() { audio::pump(); }
  void run(uint16_t color, uint16_t n) {
    while (n--) {
      if (color) put(x + dx, y + dy, color);
      if (++x > x1) { x = x0; y++; }
    }
  }
  void end() {}
};
static uint32_t faceBeats = 0;
static void fxFace(float t, emo::Face &face) {
  fxTunnel(t);
  fade(70);
  if (F.beat) {
    switch (faceBeats++ % 8) {
      case 0: face.look(-1, 0); break;
      case 2: face.look(1, 0); break;
      case 3: face.wink(); break;
      case 4: face.look(0, -0.7f); break;
      case 6: face.look(0, 0); break;
      case 7: face.blink(); burst(6, CX, 18, 70); break;
    }
  }
  emo::Mood want = t < LEN[FACE] / 2 ? emo::LOVE : emo::HAPPY;
  if (face.mood() != want) face.setMood(want);
  face.setTalk(F.level);
  face.update(DT);
  face.invalidate();                                   // whole eyes every frame: the background moves
  FbSink sink;
  sink.dx = (int16_t)(sinf(T * 3.1f) * 7);
  sink.dy = (int16_t)(3 - F.beatEnv * 10);
  face.render(sink);
  particles();
}

struct Star { float x, y, z; };
static Star stars[90];
static void star(Star &s, float z) { s.x = frand(-1, 1); s.y = frand(-0.8f, 0.8f); s.z = z; }
static void fxStars(float) {
  fade(150);
  float speed = (0.25f + F.level * 1.1f + F.beatEnv * 1.6f) * DT;
  for (auto &s : stars) {
    float pz = s.z;
    s.z -= speed;
    if (s.z < 0.05f) { star(s, frand(0.9f, 1.4f)); continue; }
    int x0 = CX + (int)(s.x / pz * 70), y0 = CY + (int)(s.y / pz * 70);
    int x1 = CX + (int)(s.x / s.z * 70), y1 = CY + (int)(s.y / s.z * 70);
    if (x1 < -20 || x1 > W + 20 || y1 < -20 || y1 > H + 20) { star(s, frand(0.9f, 1.4f)); continue; }
    int b = (int)((1.4f - s.z) * 190);
    line(x0, y0, x1, y1, scale(mix(CYAN, WHITE, b > 256 ? 256 : b), b > 256 ? 256 : b < 40 ? 40 : b));
  }
  if (F.beatEnv > 0.7f) disc(CX, CY, (int)(F.beatEnv * 4), WHITE);
}

static void fxHearts(float t) {
  int pulse = 30 + (int)(F.beatEnv * 110);
  for (int i = 0; i < N; i++) {
    int k = pulse - tRad[i] / 2;
    fb[i] = k > 0 ? rgb(k * 2, k / 4, k) : BLACK;
  }
  if (F.beat) burst(14, CX, CY, 95);
  heart(CX, CY - 4, 22 * (1 + 0.25f * F.beatEnv), PINK);
  particles();
  if (!lyricsMode) textShadow(title, fitX(title, 1, t), 106, 1, LIME, rgb(80, 0, 40), 2, T * 5);
}

struct Drop { float y, speed; char ch; };
static Drop drops[20];
static const char GLYPHS[] = "MASOUD0123456789<>*+=OS3";
static void fxMatrix(float t) {
  fade(205);
  for (int i = 0; i < 20; i++) {
    Drop &d = drops[i];
    int prev = (int)(d.y / 13);
    d.y += d.speed * (1 + F.level * 1.5f + F.beatEnv) * DT;
    int row = (int)(d.y / 13);
    char buf[2] = {d.ch, 0};
    if (row != prev) {
      text(buf, i * 8, prev * 13, 1, CYAN);
      d.ch = GLYPHS[rnd() % (sizeof GLYPHS - 1)];
      buf[0] = d.ch;
    }
    text(buf, i * 8, row * 13, 1, mix(CYAN, WHITE, 200));
    if (d.y > H + 50) { d.y = -frand(0, 80); d.speed = frand(40, 120); }
  }
  if (t > 2) {
    const char *m = "MASOUD OS";
    int w = textW(m, 1), x = (W - w) / 2;
    rect(x - 6, CY - 10, w + 12, 20, BLACK);
    text(m, x, CY - 6, 1, F.beatEnv > 0.5f ? WHITE : CYAN);
  }
}

static const char MSG[] = "       ***  MASOUD OS  ***  LOVE ME, LOVE ME NOT...  ***  KOL NHAR, MAS3OUD!  ***  NOW PLAYING: ";
static void fxScroller(float t) {
  fill(NIGHT);
  static const uint16_t bars[3] = {YELLOW, CYAN, PINK};
  for (int k = 0; k < 3; k++) {
    int yc = CY + (int)(sinf(T * 1.7f + k * 2.1f) * 44);
    for (int j = -9; j <= 9; j++) rect(0, yc + j, W, 1, scale(bars[k], 256 - abs(j) * 26));
  }
  static char msg[sizeof MSG + 44];
  snprintf(msg, sizeof msg, "%s%s   ", MSG, title);
  int w = textW(msg, 2), x = W - (int)fmodf(t * 75, (float)(w + W));
  text(msg, x + 2, CY - 11, 2, BLACK, 16, T * 3);
  text(msg, x, CY - 13, 2, WHITE, 16, T * 3, true);
}

// Glitch-in at the start of every scene: torn rows and a flash.
static void transition() {
  if (sceneT >= 0.35f) return;
  float k = 1 - sceneT / 0.35f;
  int amp = (int)(k * 26);
  for (int y = 0; y < H; y += 4) {
    int sh = amp ? (int)(rnd() % (2 * amp + 1)) - amp : 0;
    if (!sh) continue;
    for (int r = y; r < y + 4 && r < H; r++) {
      uint16_t *row = fb + r * W;
      if (sh > 0) { memmove(row + sh, row, (W - sh) * 2); memset(row, 0, sh * 2); }
      else { memmove(row, row - sh, (W + sh) * 2); memset(row + W + sh, 0, -sh * 2); }
    }
  }
  if (sceneT < 0.12f) for (int i = 0; i < N; i++) fb[i] = mix(fb[i], WHITE, (int)((1 - sceneT / 0.12f) * 200));
}

// ---- kinetic lyrics -------------------------------------------------------------------
// While a lyric line is on, it takes the whole screen like a lyric video: the words come in
// one by one as they are sung, in a marker font (Segoe Print Bold), each line in one of four
// layouts. POP: one huge word at a time. STACK: a word per row, each row as big as it fits.
// TILT: the line as a tilted block. SCATTER: words thrown around the screen at angles.
// Paper and ink change every line; the first pair is a nod to a cyan OLED.

enum KStyle : uint8_t { POP, STACK, TILT, SCATTER };
struct KWord { char text[20]; int16_t w; float x, y, scale, angle, born; };
static KWord kw[16];
static uint8_t kwN = 0, kStyle = POP, kPal = 0, kShown = 0;
static uint32_t kLines = 0;
static float kAge = 0;
static uint8_t inkMask[256 * 32];
static const uint16_t PAPER[4] = {rgb(140, 245, 255), NIGHT, YELLOW, rgb(26, 8, 30)};
static const uint16_t INKC[4] = {BLACK, CYAN, NIGHT, PINK};

static const inkfont::Glyph &inkGlyph(char c) { if (c < 32 || c > 126) c = '?'; return inkfont::GLYPHS[c - 32]; }
static int inkW(const char *s) { int w = 0; for (; *s; s++) w += inkGlyph(*s).advance; return w > 256 ? 256 : w; }

// A word into the 1-byte-per-pixel mask (256 x 32), at the font's own size.
static int inkRender(const char *s) {
  int w = inkW(s);
  for (int y = 0; y < inkfont::HEIGHT; y++) memset(inkMask + y * 256, 0, w);
  for (int x = 0; *s; s++) {
    const inkfont::Glyph &g = inkGlyph(*s);
    for (int i = 0; i < g.width && x + i < 256; i++) {
      uint32_t bits = inkfont::COLS[g.start + i];
      for (int y = 0; bits; y++, bits >>= 1) if (bits & 1) inkMask[y * 256 + x + i] = 1;
    }
    x += g.advance;
  }
  return w;
}

// The mask scaled by sc and turned by ang (radians) around its center, onto (cx, cy).
static void inkDraw(int w, float cx, float cy, float sc, float ang, uint16_t col) {
  const int h = inkfont::HEIGHT;
  float c = cosf(ang), sn = sinf(ang), inv = 1.0f / sc;
  float hw = w * sc * 0.5f, hh = h * sc * 0.5f, r = sqrtf(hw * hw + hh * hh) + 1;
  int x0 = (int)(cx - r), x1 = (int)(cx + r), y0 = (int)(cy - r), y1 = (int)(cy + r);
  if (x0 < 0) x0 = 0;
  if (y0 < 0) y0 = 0;
  if (x1 > W - 1) x1 = W - 1;
  if (y1 > H - 1) y1 = H - 1;
  for (int y = y0; y <= y1; y++) {
    float dy = y - cy;
    for (int x = x0; x <= x1; x++) {
      float dx = x - cx;
      float u = (dx * c + dy * sn) * inv + w * 0.5f, v = (-dx * sn + dy * c) * inv + h * 0.5f;
      if (u < 0 || v < 0) continue;
      int ui = (int)u, vi = (int)v;
      if (ui < w && vi < h && inkMask[vi * 256 + ui]) fb[y * W + x] = col;
    }
  }
}

// Words packed into rows no wider than maxW (font px); each row scaled to fill the screen width
// (up to cap), all shrunk together if the block is too tall. align: 0 center, 1 left, 2 right.
static void kRows(int maxW, float cap, int align, float jitter) {
  const int sp = inkGlyph(' ').advance;
  const float lh = 25;                       // a written line, in font px (the 32 px cell has air)
  int first[17], rw[16], nr = 0, cur = -1;
  for (int i = 0; i < kwN; i++) {
    if (cur >= 0 && cur + sp + kw[i].w <= maxW) { cur += sp + kw[i].w; continue; }
    if (nr) rw[nr - 1] = cur;
    first[nr++] = i;
    cur = kw[i].w;
  }
  rw[nr - 1] = cur;
  first[nr] = kwN;
  float sc[16], total = 0;
  for (int r = 0; r < nr; r++) { sc[r] = fminf(cap, 150.0f / rw[r]); total += lh * sc[r]; }
  float k = total > 122 ? 122 / total : 1, y = CY - total * k / 2;
  for (int r = 0; r < nr; r++) {
    float s = sc[r] * k, px = rw[r] * s;
    float x = align == 1 ? 5 : align == 2 ? W - 5 - px : (W - px) / 2, yc = y + lh * s / 2;
    for (int i = first[r]; i < first[r + 1]; i++) {
      kw[i].scale = s;
      kw[i].x = x + kw[i].w * s / 2;
      kw[i].y = yc;
      kw[i].angle = frand(-jitter, jitter);
      x += (kw[i].w + sp) * s;
    }
    y += lh * s;
  }
}

// Half the width and height of a word's box once scaled and turned.
static void kExtent(const KWord &k, float &ex, float &ey) {
  float c = fabsf(cosf(k.angle)), sn = fabsf(sinf(k.angle)), w = k.w * k.scale, h = 25 * k.scale;
  ex = (w * c + h * sn) / 2;
  ey = (w * sn + h * c) / 2;
}

// Shrink the whole block toward the center until every word is on the screen.
static void kFit() {
  float fx = 1, fy = 1;
  for (int i = 0; i < kwN; i++) {
    float ex, ey;
    kExtent(kw[i], ex, ey);
    float dx = fabsf(kw[i].x - CX) + ex, dy = fabsf(kw[i].y - CY) + ey;
    if (dx > W / 2 - 3) fx = fminf(fx, (W / 2 - 3) / dx);
    if (dy > H / 2 - 3) fy = fminf(fy, (H / 2 - 3) / dy);
  }
  float f = fminf(fx, fy);
  if (f >= 1) return;
  for (int i = 0; i < kwN; i++) {
    kw[i].scale *= f;
    kw[i].x = CX + (kw[i].x - CX) * f;
    kw[i].y = CY + (kw[i].y - CY) * f;
  }
}

static void kLayout(const char *line) {
  kwN = 0;
  int total = 0;
  for (const char *p = line; *p && kwN < 16;) {
    while (*p == ' ') p++;
    if (!*p) break;
    KWord &k = kw[kwN];
    int n = 0;
    while (*p && *p != ' ') { if (n < (int)sizeof k.text - 1) k.text[n++] = toupper((unsigned char)*p); p++; }
    k.text[n] = 0;
    k.w = inkW(k.text);
    total += k.w;
    kwN++;
  }
  kLines++;
  kPal = kLines % 4;
  static const uint8_t cycle[6] = {STACK, TILT, SCATTER, POP, STACK, TILT};
  kStyle = kwN <= 2 ? POP : cycle[kLines % 6];
  if (kStyle == POP && kwN > 5) kStyle = TILT;
  if (kStyle == SCATTER && kwN > 9) kStyle = STACK;
  if (kStyle == POP) {
    for (int i = 0; i < kwN; i++) {
      kw[i].scale = fminf(4.0f, fminf(148.0f / kw[i].w, 100.0f / 25));
      kw[i].x = CX + frand(-5, 5); kw[i].y = CY + frand(-5, 5); kw[i].angle = frand(-0.08f, 0.08f);
    }
  } else if (kStyle == STACK) {
    kRows(kwN <= 6 ? 1 : total / 4 + 1, 3.0f, kLines % 3, 0.05f);
  } else if (kStyle == TILT) {
    int widest = 0;
    for (int i = 0; i < kwN; i++) if (kw[i].w > widest) widest = kw[i].w;
    kRows(total / 2 > widest ? total / 2 : widest, 2.4f, 0, 0);
    float a = (kLines & 1 ? 1 : -1) * frand(0.10f, 0.2f), c = cosf(a), sn = sinf(a);
    for (int i = 0; i < kwN; i++) {
      float dx = kw[i].x - CX, dy = kw[i].y - CY;
      kw[i].x = CX + dx * c - dy * sn; kw[i].y = CY + dx * sn + dy * c;
      kw[i].scale *= 0.92f; kw[i].angle = a;
    }
  } else {                                     // SCATTER: a word per cell of a 3 x 3 grid, cells shuffled
    uint8_t cell[9] = {0, 1, 2, 3, 4, 5, 6, 7, 8};
    for (int i = 8; i > 0; i--) { int j = rnd() % (i + 1); uint8_t t = cell[i]; cell[i] = cell[j]; cell[j] = t; }
    for (int i = 0; i < kwN; i++) {            // each word fits its own 53 x 42 cell, turned
      int cx = cell[i] % 3, cy = cell[i] / 3;
      KWord &k = kw[i];
      k.angle = frand(-0.4f, 0.4f);
      float c = fabsf(cosf(k.angle)), sn = fabsf(sinf(k.angle));
      float fit = fminf(52.0f / (k.w * c + 25 * sn), 40.0f / (k.w * sn + 25 * c));
      k.scale = fminf(frand(1.0f, 1.8f), fit);
      float ex, ey;
      kExtent(k, ex, ey);
      float mx = 26.5f - ex, my = 21 - ey;      // room left in the cell to wander
      k.x = 26.5f + cx * 53 + (mx > 0 ? frand(-mx, mx) : 0);
      k.y = 22 + cy * 42 + (my > 0 ? frand(-my, my) : 0);
    }
  }
  kFit();
  kAge = 0; kShown = 0;
}

static void fxKinetic() {
  uint16_t paper = PAPER[kPal], ink = INKC[kPal];
  if (kAge < 0.05f) { uint16_t t = paper; paper = ink; ink = t; }   // a one-frame cut flash on each new line
  fill(paper);
  int shown = sung == 255 ? kwN : sung < kwN ? sung : kwN;
  if (sung == 255 && kStyle == POP) shown = (int)(kAge / 0.35f) % (kwN ? kwN : 1) + 1;
  while (kShown < shown) kw[kShown++].born = kAge;
  for (int i = kStyle == POP ? (shown ? shown - 1 : 0) : 0; i < shown; i++) {
    float a = kAge - kw[i].born, pop = a < 0.14f ? 1.35f - 0.35f * (a / 0.14f) : 1.0f;
    float shake = i == shown - 1 ? F.beatEnv * 1.6f : 0;
    inkDraw(inkRender(kw[i].text), kw[i].x + frand(-shake, shake), kw[i].y + frand(-shake, shake),
            kw[i].scale * pop, kw[i].angle, ink);
  }
  if (kStyle == POP) heart(W - 15, 14, 6 * (1 + 0.35f * F.beatEnv), ink);
}

static void cue(char kind, const char *s) {
  if (kind == 'L') {
    strncpy(lyric, s, sizeof lyric - 1);
    lyric[sizeof lyric - 1] = 0;
    sung = 0; lyricAge = 0; lyricsMode = true;
    kLayout(lyric);
  } else if (kind == 'W') sung = (uint8_t)atoi(s);
  else if (kind == 'C') lyric[0] = 0;
  else if (kind == 'T') setTitle(s);
}

static void enter(uint8_t s) {
  scene = s; sceneT = 0;
  if (s == DAISY) daisyReset(0);
  if (s == STARS) { fill(BLACK); for (auto &st : stars) star(st, frand(0.1f, 1.4f)); }
  if (s == MATRIX) { fill(BLACK); for (auto &d : drops) { d.y = -frand(0, 120); d.speed = frand(40, 120); d.ch = 'M'; } }
  if (s == EQ) for (auto &p : peaks) p = 0;
}

// ---- running the show -----------------------------------------------------------------

static bool begin() {
  if (!ready) {
    fb = (uint16_t *)malloc(N * 2);
    tAng = (uint8_t *)malloc(N); tDep = (uint8_t *)malloc(N); tRad = (uint8_t *)malloc(N);
    if (!fb || !tAng || !tDep || !tRad) return false;
    for (int i = 0; i < 256; i++) SIN[i] = (int8_t)lrintf(sinf(i * 6.2832f / 256) * 127);
    for (int y = 0, i = 0; y < H; y++)
      for (int x = 0; x < W; x++, i++) {
        float dx = x - CX + 0.5f, dy = y - CY + 0.5f, d = sqrtf(dx * dx + dy * dy);
        tAng[i] = (uint8_t)(int)(atan2f(dy, dx) * 128 / 3.14159f + 256);
        tDep[i] = (uint8_t)(int)(2400 / (d + 1));
        tRad[i] = (uint8_t)fminf(255, d * 2.5f);
      }
    const uint16_t stops[7] = {NIGHT, CYAN, LIME, YELLOW, HARISSA, PINK, NIGHT};
    for (int i = 0; i < 256; i++) { int s = i * 6 / 256, f = (i * 6 % 256); pal[i] = mix(stops[s], stops[s + 1], f); }
    for (int i = 0; i < 128; i++) hann[i] = 0.5f - 0.5f * cosf(6.2832f * i / 127);
    for (int k = 0; k < 64; k++) { cosT[k] = cosf(6.2832f * k / 128); sinT[k] = sinf(6.2832f * k / 128); }
    for (int b = 0; b <= 16; b++) edge[b] = (uint8_t)lrintf(2 * powf(32, b / 16.0f));
    for (int b = 1; b <= 16; b++) if (edge[b] <= edge[b - 1]) edge[b] = edge[b - 1] + 1;
    if (edge[16] > 64) edge[16] = 64;
    rngState ^= esp_random();
    ready = true;
  }
  for (auto &p : parts) p.life = 0;
  lyric[0] = 0; lyricsMode = false;
  fill(BLACK);
  enter(TITLE);
  return true;
}

static void setTitle(const char *s) {
  size_t n = 0;
  for (; *s && n < sizeof title - 1; s++) if (*s >= 32 && *s <= 126) title[n++] = *s;
  title[n] = 0;
}

static void frame(float dt, emo::Face &face) {
  DT = dt; T += dt; sceneT += dt;
  if (sceneT >= LEN[scene]) enter((scene + 1) % SCENES);
  analyze();
  if (lyric[0]) {                       // a lyric line is on: it gets the whole screen
    kAge += dt;
    fxKinetic();
    return;
  }
  switch (scene) {
    case TITLE: fxTitle(sceneT); break;
    case PLASMA: fxPlasma(sceneT); break;
    case DAISY: fxDaisy(sceneT); break;
    case TUNNEL: fxTunnel(sceneT); if (!lyricsMode) textShadow("MASOUD OS", 4, H - 16, 1, LIME, NIGHT); break;
    case EQ: fxEq(sceneT); break;
    case FACE: fxFace(sceneT, face); break;
    case STARS: fxStars(sceneT); break;
    case HEARTS: fxHearts(sceneT); break;
    case MATRIX: fxMatrix(sceneT); break;
    default: fxScroller(sceneT); break;
  }
  transition();
}

static const char *sceneName() {
  static const char *names[SCENES] = {"title", "plasma", "daisy", "tunnel", "eq", "face", "stars", "hearts", "matrix", "scroller"};
  return names[scene];
}

}  // namespace show
