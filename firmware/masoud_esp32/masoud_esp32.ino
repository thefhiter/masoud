// Masoud, the lucky desk buddy, on an ESP32-WROOM-32 (NodeMCU-32 38-pin)
// with the Waveshare 1.8" LCD for micro:bit (ST7735S, 160x128) and one speaker.
// Same face, same moods, same Serial commands and the same PC voice protocol
// as firmware/masoud_uno, so tools/masoud_live.py finds and drives him as is.
//   n Labes (calm)   h Mrigel! (happy)   s Mghboun (sad)   a Harissa! (angry)
//   u Ya mimti! (surprised)   z Na3sen (sleepy)   l Mghrom (in love)
//   ? Chkoun?! (suspicious)   d Dawkha! (dizzy)   t speaker test tone
//   b blink  w wink  4/6/8/2 look left/right/up/down  5 center  x autonomous on/off
//   v the screen show (effects that dance to his sound, show.h)   f his face again
//   0x02 <title> newline: the song title the show displays
//
// Wiring (LCD header order: VCC GND MISO MOSI SCK LCD_CS RAM_CS DC RST BL):
//   LCD VCC -> 3V3 (never 5V: the panel is 3.3 V only)   LCD GND -> GND
//   LCD SCK -> GPIO18   LCD MOSI -> GPIO23   LCD_CS -> GPIO5
//   LCD DC  -> GPIO16   LCD RST  -> GPIO17
//   MISO, RAM_CS, BL: leave unconnected (the backlight is on by default)
//   Speaker: GPIO25 --[100 ohm]-- speaker -- GND   (see masoud_audio.h)
// GPIO 21/22 (I2C, for the shake sensor) and 26/27/32/33 (I2S mic) stay free.

#include <SPI.h>
#include "emo_face.h"
#include "splash.h"
#include "masoud_audio.h"
#include "show.h"

#define TFT_SCK  18
#define TFT_MOSI 23
#define TFT_CS    5
#define TFT_DC   16
#define TFT_RST  17

const int16_t XOFF = 1, YOFF = 2;   // panel RAM offset in landscape
const SPISettings SPI_FAST(16000000, MSBFIRST, SPI_MODE0);
const uint32_t FRAME_US = 20000;    // 50 fps is plenty for eyes

// cmd, nArgs, args..., delay ms (255 = 500 ms). Adafruit "green tab" setup,
// RGB order (verified on this panel).
const uint8_t INIT[] = {
  0x01, 0, 150,
  0x11, 0, 255,
  0xB1, 3, 0x01, 0x2C, 0x2D, 0,
  0xB2, 3, 0x01, 0x2C, 0x2D, 0,
  0xB3, 6, 0x01, 0x2C, 0x2D, 0x01, 0x2C, 0x2D, 0,
  0xB4, 1, 0x07, 0,
  0xC0, 3, 0xA2, 0x02, 0x84, 0,
  0xC1, 1, 0xC5, 0,
  0xC2, 2, 0x0A, 0x00, 0,
  0xC3, 2, 0x8A, 0x2A, 0,
  0xC4, 2, 0x8A, 0xEE, 0,
  0xC5, 1, 0x0E, 0,
  0x20, 0, 0,
  0x36, 1, 0x60, 0,
  0x3A, 1, 0x05, 0,
  0xE0, 16, 0x02, 0x1C, 0x07, 0x12, 0x37, 0x32, 0x29, 0x2D, 0x29, 0x25, 0x2B, 0x39, 0x00, 0x01, 0x03, 0x10, 0,
  0xE1, 16, 0x03, 0x1D, 0x07, 0x06, 0x2E, 0x2C, 0x29, 0x2D, 0x2E, 0x2E, 0x37, 0x3F, 0x00, 0x00, 0x02, 0x10, 0,
  0x13, 0, 10,
  0x29, 0, 100,
};

void command(uint8_t c) {
  digitalWrite(TFT_DC, LOW);
  SPI.write(c);
  digitalWrite(TFT_DC, HIGH);
}

void initPanel() {
  digitalWrite(TFT_RST, LOW);
  delay(20);
  digitalWrite(TFT_RST, HIGH);
  delay(150);
  SPI.beginTransaction(SPI_FAST);
  digitalWrite(TFT_CS, LOW);
  for (uint16_t i = 0; i < sizeof INIT;) {
    command(INIT[i++]);
    uint8_t n = INIT[i++];
    while (n--) SPI.write(INIT[i++]);
    uint8_t ms = INIT[i++];
    if (ms) delay(ms == 255 ? 500 : ms);
  }
  digitalWrite(TFT_CS, HIGH);
  SPI.endTransaction();
}

// Where emo::Face sends each frame: one window, then runs of color. Pixels
// collect in a buffer and leave in bursts, so the SPI bus never idles per run.
struct Panel {
  uint8_t buf[1024];
  uint16_t n = 0;
  void flush() {
    if (n) SPI.writeBytes(buf, n);
    n = 0;
  }
  void window(int16_t x0, int16_t y0, int16_t x1, int16_t y1) {
    SPI.beginTransaction(SPI_FAST);
    digitalWrite(TFT_CS, LOW);
    x0 += XOFF; x1 += XOFF; y0 += YOFF; y1 += YOFF;
    command(0x2A); SPI.write(x0 >> 8); SPI.write(x0); SPI.write(x1 >> 8); SPI.write(x1);
    command(0x2B); SPI.write(y0 >> 8); SPI.write(y0); SPI.write(y1 >> 8); SPI.write(y1);
    command(0x2C);
  }
  void run(uint16_t color, uint16_t count) {
    uint8_t hi = color >> 8, lo = color;
    while (count--) {
      if (n >= sizeof buf) flush();
      buf[n++] = hi;
      buf[n++] = lo;
    }
  }
  void row() { audio::pump(); }   // keep streamed speech flowing mid-frame
  void end() {
    flush();
    digitalWrite(TFT_CS, HIGH);
    SPI.endTransaction();
  }
};

// Ask the panel for its power mode (RDDPM, 0Ah). It answers on its data line,
// so the SPI peripheral lets go of the pins and the read is bit-banged.
// 0x9C = awake with the display on; 0x00 or 0xFF = nobody answered.
uint8_t panelPowerMode() {
  SPI.end();
  pinMode(TFT_SCK, OUTPUT);
  pinMode(TFT_MOSI, OUTPUT);
  digitalWrite(TFT_SCK, LOW);
  digitalWrite(TFT_DC, LOW);
  digitalWrite(TFT_CS, LOW);
  uint8_t c = 0x0A;
  for (uint8_t i = 0; i < 8; i++) {
    digitalWrite(TFT_MOSI, c & 0x80 ? HIGH : LOW);
    delayMicroseconds(1);
    digitalWrite(TFT_SCK, HIGH);
    delayMicroseconds(1);
    if (i == 7) pinMode(TFT_MOSI, INPUT_PULLUP);   // release SDA for the answer
    digitalWrite(TFT_SCK, LOW);
    c <<= 1;
  }
  digitalWrite(TFT_DC, HIGH);
  uint8_t v = 0;
  for (uint8_t i = 0; i < 8; i++) {
    delayMicroseconds(1);
    digitalWrite(TFT_SCK, HIGH);
    delayMicroseconds(1);
    v = (v << 1) | (digitalRead(TFT_MOSI) ? 1 : 0);
    digitalWrite(TFT_SCK, LOW);
  }
  digitalWrite(TFT_CS, HIGH);
  pinMode(TFT_MOSI, OUTPUT);
  SPI.begin(TFT_SCK, -1, TFT_MOSI, -1);
  return v;
}

// Mood names in Derja, in emo::Mood order (masoud_live.py matches these).
const char *const MOOD_NAMES[] = {"Labes", "Mrigel!", "Mghboun", "Harissa!", "Ya mimti!",
                                  "Na3sen", "Mghrom", "Chkoun?!", "Dawkha! Bchwaya 3liya!"};

void printMood(emo::Mood m) {
  Serial.print('[');
  Serial.print(MOOD_NAMES[m]);
  Serial.println(']');
}

void printWiring() {
  Serial.println(F("  LCD VCC->3V3  GND->GND  SCK->GPIO18  MOSI->GPIO23"));
  Serial.println(F("  LCD_CS->GPIO5  DC->GPIO16  RST->GPIO17  (MISO, RAM_CS, BL: nothing)"));
}

void drawSplash() {
  Panel p;
  p.window(0, 0, emo::W - 1, emo::H - 1);
  for (int16_t y = 0; y < emo::H; y++)
    for (int16_t x = 0; x < emo::W; x++) p.run(splash::pixel(x, y), 1);
  p.end();
}

emo::Face face;
Panel panel;
emo::Mood shownMood = emo::NEUTRAL;
uint32_t lastMicros, lastFrame, lastCheck, fpsStart;
uint16_t frames;
uint32_t updateMicros, drawMicros;
bool panelSeen = false;
bool showMode = false, faceAutoBefore = true;

// The show's frame buffer to the panel, in strips, with the voice fed in between.
void pushFrame() {
  Panel p;
  p.window(0, 0, show::W - 1, show::H - 1);
  for (int y = 0; y < show::H; y += 16) {
    SPI.writePixels(show::fb + y * show::W, show::W * 16 * 2);
    audio::pump();
  }
  p.end();
}

void startShow() {
  if (!show::begin()) { Serial.println(F("SHOW: not enough memory")); return; }
  if (!showMode) faceAutoBefore = face.autoMode();
  face.setAuto(false);
  showMode = true;
  Serial.println(F("SHOW: on"));
}

void stopShow() {
  if (!showMode) return;
  showMode = false;
  show::fill(0);
  pushFrame();                       // a black screen, then his face draws itself again
  face.setAuto(faceAutoBefore);
  face.setMood(emo::HAPPY);
  face.look(0, 0);
  face.invalidate();
  Serial.println(F("SHOW: off"));
}

// 0x02 <title> newline: what the show writes as the song's name.
void readTitle() {
  char buf[40];
  uint8_t n = 0;
  uint32_t t0 = millis();
  while (millis() - t0 < 300) {
    if (!Serial.available()) { delay(1); continue; }
    char c = Serial.read();
    if (c == '\n' || c == '\r') break;
    if (n < sizeof buf - 1) buf[n++] = c;
  }
  buf[n] = 0;
  show::setTitle(buf);
  Serial.print(F("SHOW: title ")); Serial.println(buf);
}

void setup() {
  Serial.setRxBufferSize(4096);   // speech arrives in bursts; never drop a byte
  Serial.begin(921600);           // 16 kHz sound needs 16 KB/s: 115200 baud carries 11.5
  pinMode(TFT_CS, OUTPUT);
  pinMode(TFT_DC, OUTPUT);
  pinMode(TFT_RST, OUTPUT);
  digitalWrite(TFT_CS, HIGH);
  SPI.begin(TFT_SCK, -1, TFT_MOSI, -1);
  audio::begin();
  initPanel();
  drawSplash();
  audio::hello();
  Serial.println();
  Serial.println(F("Aslema! Ena Masoud. Kol nhar, mas3oud.  (ESP32)"));
  uint8_t pm = panelPowerMode();
  if (pm == 0x9C) {
    panelSeen = true;
    Serial.println(F("screen: OK (power mode 9C)"));
  } else {
    Serial.print(F("screen: NO ANSWER (power mode 0x")); Serial.print(pm, HEX);
    Serial.println(F("). Check the wiring:"));
    printWiring();
  }
  Serial.println(F("Moods: n Labes, h Mrigel!, s Mghboun, a Harissa!, u Ya mimti!,"));
  Serial.println(F("       z Na3sen, l Mghrom, ? Chkoun?!, d Dawkha! (shake)"));
  Serial.println(F("b blink, w wink, 4 6 8 2 5 look, x autonomous on/off, t speaker test"));
  uint32_t t0 = millis();
  while (millis() - t0 < 2200) { audio::pump(); delay(5); }
  lastMicros = micros();
  lastFrame = 0;
  lastCheck = fpsStart = millis();
}

void loop() {
  audio::pump();
  while (!audio::isStreaming() && Serial.available()) {
    char c = Serial.read();
    if (c == audio::START) { audio::beginStream(); break; }   // the rest is speech
    if (c == 0x05) { Serial.println(F("MASOUD v2 16000 mulaw")); continue; }  // "who are you?": name and sound format
    if (c == 't') { audio::testTone(); Serial.println(F("TEST TONE: 1 kHz for 1.5 s")); continue; }
    if (c == 'p') { audio::printStats(); continue; }
    if (c == 'i') { audio::setSmooth(!audio::isSmooth()); audio::printStats(); continue; }
    if (c == 'v') { startShow(); continue; }
    if (c == 'f') { stopShow(); continue; }
    if (c == 0x02) { readTitle(); continue; }
    if (face.command(c)) {
      Serial.print(F("> ")); Serial.print(c);
      if (c == 'x') Serial.print(face.autoMode() ? F(" auto on") : F(" auto off"));
      Serial.println();
    }
  }

  static char cueText[64];
  char cueKind;
  while (audio::takeCue(cueKind, cueText))      // lyrics riding in the music, due now
    if (showMode) {
      show::cue(cueKind, cueText);
      if (cueKind == 'L') Serial.printf("lyric line at %.2f s (%u chars)\n", audio::played / (float)audio::RATE, (unsigned)strlen(cueText));
    }

  uint32_t now = micros();
  if (showMode) {
    float dt = (now - lastMicros) * 1e-6f;
    lastMicros = now;
    if (dt > 0.1f) dt = 0.1f;
    uint32_t t1 = micros();
    show::frame(dt, face);
    uint32_t t2 = micros();
    pushFrame();
    updateMicros += t2 - t1;
    drawMicros += micros() - t2;
    frames++;
    uint32_t ms = millis();
    if (ms - fpsStart >= 5000) {
      Serial.printf("show fps %lu (%s, effect %lu us, push %lu us)%s\n", (unsigned long)frames * 1000UL / (ms - fpsStart), show::sceneName(),
                    updateMicros / frames, drawMicros / frames, show::F.live ? " music" : "");
      frames = 0; updateMicros = drawMicros = 0; fpsStart = ms;
    }
    delay(1);
    return;
  }
  if (now - lastFrame < FRAME_US) { delay(1); return; }
  lastFrame = now;
  float dt = (now - lastMicros) * 1e-6f;
  lastMicros = now;
  if (dt > 0.1f) dt = 0.1f;
  static float talk = 0;
  float level = audio::talking() ? audio::takePeak() / 90.0f : 0;
  talk += ((level > 1 ? 1 : level) - talk) * (level > talk ? 0.6f : 0.25f);
  face.setTalk(talk);
  face.update(dt);
  if (face.mood() != shownMood) { shownMood = face.mood(); printMood(shownMood); audio::playMood(shownMood); }
  uint32_t t1 = micros();
  face.render(panel);
  drawMicros += micros() - t1;
  updateMicros += t1 - now;
  frames++;

  uint32_t ms = millis();
  // Every 2 s ask the panel if it is still awake. Re-initialize only a panel
  // that answered before (a never-answering one is a wiring problem), and
  // never mid-speech.
  static bool panelWarned = false;
  if (ms - lastCheck > 2000 && !audio::isStreaming()) {
    lastCheck = ms;
    uint8_t pm = panelPowerMode();
    if (pm == 0x9C) panelSeen = true;
    else if (panelSeen) {    // a loose RST/VCC wire reset the panel: set it up, repaint all
      Serial.print(F("panel was reset (power mode 0x")); Serial.print(pm, HEX); Serial.println(F(")"));
      initPanel();
      face.invalidate();
    } else if (!panelWarned) {
      panelWarned = true;
      Serial.println(F("screen does not answer: check its wiring (sound still works)"));
      printWiring();
    }
  }
  if (ms - fpsStart >= 5000) {
    Serial.print(F("fps ")); Serial.print(frames * 1000UL / (ms - fpsStart));
    Serial.print(F("  (update ")); Serial.print(updateMicros / frames);
    Serial.print(F(" us, draw ")); Serial.print(drawMicros / frames); Serial.println(F(" us per frame)"));
    frames = 0;
    updateMicros = drawMicros = 0;
    fpsStart = ms;
  }
}
