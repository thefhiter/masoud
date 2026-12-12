# masoud — the lucky desk buddy

<img src="brand/masoud-wordmark.svg" width="360" alt="masoud wordmark: the o is Masoud's winking robot head">

**Masoud** (مسعود, "the lucky one") is a Tunisian desk buddy robot: a face that shows how he
feels, a voice, a shake sensor, and an AI mind you choose on day one, on your own computer,
in the cloud, or none at all. He speaks English, French and Arabic. *Kol nhar, mas3oud*: every day, a lucky one.

| Folder | What's in it |
|---|---|
| [`brand/`](brand/) | Logo files as plain SVG paths, and [`launch-book.html`](brand/launch-book.html), the cinematic brand and launch book (open it in a browser): a live 3D Masoud whose eyes follow your pointer, name, logo rules, colors, type, Derja voice, first-run setup, parts, pricing, 90-day plan. |
| [`firmware/masoud_uno/`](firmware/masoud_uno/) | The first prototype: Masoud's face on an Arduino Uno + Waveshare 1.8" ST7735S screen. |
| [`firmware/masoud_esp32/`](firmware/masoud_esp32/) | The same Masoud on an ESP32-WROOM-32 (NodeMCU-32, 38 pins): same face, moods, commands and PC voice, 50 fps, a 256 ms voice buffer. The step toward Wi-Fi, a mic and a shake sensor. |
| [`tools/`](tools/) | `masoud_live.py` keeps him talking and serves the chat page (`masoud_chat.html`), `masoud_mind.py` is his AI mind, `masoud_say.py` makes him say anything. `emo_preview.cpp` renders the face on a PC with the same code, `make_splash.py` builds the boot wordmark, `make_logos.py` builds the logo SVGs. |
| [`docs/`](docs/) | Images used here. |

## The face today

<img src="docs/masoud-splash.png" width="320" alt="Boot screen: Masoud's winking night head on Lucky Yellow above the word masoud"> <img src="docs/masoud-eyes.gif" width="320" alt="Masoud's eyes waking up, looking around and changing mood">

<img src="docs/masoud-moods.png" alt="Nine moods: Labes, Mrigel!, Mghboun, Harissa!, Ya mimti!, Na3sen, Mghrom, Chkoun?!, Dawkha!">

He boots on his logo with a hello chirp, then lives on his own: glowing eyes with sparkles,
blinks, glances, blush when he's happy, and every few seconds a mood with its own sound. Drive him from the Serial Monitor (115200), one key at a time:

| Key | Mood | Key | Mood |
|---|---|---|---|
| `n` | *Labes*, calm | `z` | *Na3sen*, sleepy with Zzz |
| `h` | *Mrigel!*, happy | `l` | *Mghrom*, heart eyes |
| `s` | *Mghboun*, sad | `?` | *Chkoun?!*, suspicious |
| `a` | *Harissa!*, angry | `d` | *Dawkha!*, dizzy: what the shake sensor will trigger |
| `u` | *Ya mimti!*, surprised | `b` `w` | blink, wink |

`4 6 8 2 5` look around, `x` turns autonomous mode on and off. Each mood change is printed in Derja.

### Wiring

<img src="docs/masoud-wiring.svg" alt="Wiring: screen to Uno 3.3V, GND, 13, 11, 10, 9, 8; amp L and R from D3, +5V and GND; speaker 1 on L+ L-, speaker 2 on R+ R-">

The full sheet with a tick-off checklist and a guide to amp pin labels is [`docs/wiring.html`](docs/wiring.html) (open it in a browser).

**No amp?** The speakers can go straight on the Uno through one resistor (quieter):

<img src="docs/masoud-wiring-no-amp.svg" alt="Without the amp: D3, a 220 ohm resistor, speaker 1, speaker 2 in series, back to GND">

`D3 --[220 Ω]-- speaker 1 -- speaker 2 -- GND`. Never leave the resistor out: a bare speaker would burn pin D3.

### His voice

Masoud uses the same **PAM8403 amp and two small speakers** as the arduino-sound-player
project. The only change is the pin: that project used D9/D10, which drive Masoud's screen,
so the amp input moves to **D3** (Timer2's free PWM output; Timer1 becomes the 8 kHz sample clock).

```
D3  -> PAM8403 left AND right input        optional: D3 --[1k]--+-- amp in, 10 nF to GND
5V  -> PAM8403 VCC
GND -> PAM8403 GND
PAM8403 L/R out -> the two speakers
```

- **Talk only (default):** the chirps are off; his only sound is his voice. Build with
  `-DMASOUD_CHIRPS=1` to bring back the robot chirps below.
- **Chirps, optional:** every mood has its own robot chirp, synthesized on the Uno
  (rising for *Mrigel!*, a sigh for *Mghboun*, a buzz for *Harissa!*, a wobble for *Dawkha!*),
  plus a hello at boot.
- **Speech from the PC:** `tools/masoud_say.py` turns text into Microsoft's multilingual voice
  Remy (`fr-FR-RemyMultilingualNeural`, the same voice in English, French and Arabic, pitched up a
  little), shapes it for 28 mm speakers and streams it over USB with the sound project's credit flow
  control. His eyes pulse while he talks. The Uno buffers 64 ms of speech (512 bytes), enough to ride
  out a hiccup on the PC: with 32 ms, one answer in five had a 25 ms click.

**He always talks:** `tools/masoud_live.py` greets you, says a line on every mood change, and after
~18 s of quiet says something by himself, in the language he last spoke. **His AI mind writes these lines**:
one call returns a fresh batch (a line for each mood and five quiet-room lines: a question about your day,
a fun fact, a tiny joke, the time of day, a kind reminder). The batch knows the weekday, the part of the day and
what you just chatted about (*How did the CNC project turn out?*) and never repeats his last lines. Batches
are voiced ahead of time, so every line still comes out at once. They are topped up whenever a mood runs
out, at most one call per 40 s (a few % of Groq's free tier). When the mind is offline or on Pet, the fixed
lines fill in (*Grr! Don't make me angry!*, *Je t'adore !*, *أحبك كثيرا!*...). The log marks AI lines `(ai)`.
Type a sentence to make him say it, or a mood key (`h s a u z l ? d n`).

- `python tools/masoud_live.py --install`: start with Windows in the background; it waits for him to
  be plugged in and reconnects after unplugging (log in `%LOCALAPPDATA%\masoud\live.log`).
- It holds his USB port, so run `python tools/masoud_live.py --stop` before uploading a sketch;
  `--uninstall` removes the autostart.

```sh
pip install edge-tts pyserial          # and ffmpeg on PATH
python tools/masoud_live.py            # he talks by himself and answers you (chat page or here)
python tools/masoud_live.py --install  # ...always, from every Windows start
python tools/masoud_say.py "Bonjour ! Je suis Massoud" --mood h
python tools/masoud_say.py "مرحبا" --preview hello.wav     # hear it without the robot
```

Listen to [`docs/masoud-voice-sample.wav`](docs/masoud-voice-sample.wav) for what he sounds like
(8 kHz, 8-bit, exactly what the robot plays).

### Chat with him: his AI mind

<img src="docs/masoud-chat.png" alt="The chat page: Masoud's live face on the left, a conversation on the right where he answers in English, French and Arabic with a mood on each answer">

While `masoud_live.py` runs, open **http://127.0.0.1:8766** (`--install` puts a *Chat with Masoud*
shortcut on the Desktop). Write in English, French or Arabic: his mind answers in the same language
(Arabizi gets Arabic), his face on the robot (and on the page) takes the answer's mood, and he says it
out loud. *Mind → Language* can fix one language instead. *He says it* mode, or a message that starts with `!`, makes him say your words exactly.
The mood buttons poke his face. If the background talker is running, `python tools/masoud_live.py`
in a terminal chats through it too.

The mind is `tools/masoud_mind.py`, the launch book's "choose his mind" on a PC. Pick it on the
page (the *Mind* button) or in `%LOCALAPPDATA%\masoud\mind.json`. In *Auto*, he uses the first one
that works. Any other choice goes first, and the rest back it up, so he never goes quiet; only Pet has no backup (no AI, on purpose):

| Mind | Needs | Speed |
|---|---|---|
| Claude API | your Anthropic key | about 1 s |
| Groq (`openai/gpt-oss-120b`) | a free key from console.groq.com | under 1 s; if Groq retires a model he moves to the next |
| Claude CLI | the `claude` CLI, signed in once with `claude auth login` | a few s |
| Ollama | Ollama running on this PC | depends on the PC |
| Pet | nothing | canned answers |

Keys stay on this PC and never go back to the page. The server only listens on 127.0.0.1 and
refuses requests from other websites. From your message, his text shows in about 1 s and his
voice starts after 3 to 5 s: the voice takes about 2 s to render.

**His languages:** `python tools/masoud_mind.py --eval` sends 12 messages (English, French, Arabic
and Arabizi) and checks the answer's language: 12/12, 1.2 s average on Groq. One voice, Remy, says all
three; whatever he says in Latin letters spells his name "Massoud", because voices read "Masoud" as
"Mazou" in French and "a sued" in English (checked with Whisper). The prompt is kept short because
Groq's free tier allows 8,000 tokens a minute; when the big model's minute is used up the smaller
one answers.

```sh
python tools/masoud_mind.py --eval --mind groq        # right language? (about 2 minutes, paced)
python tools/masoud_mind.py "Salut, ça va ?"          # test his mind alone, no robot
python tools/masoud_mind.py --chat --mind groq        # a console chat with one mind
```

### Build and flash

Wiring (Uno → LCD header): 3.3V→VCC, GND→GND, D13→SCK, D11→MOSI, D10→LCD_CS, D9→DC, D8→RST. Sound: D3 → PAM8403 (above).
The panel is 3.3 V only and RGB order (MADCTL `0x60`). Close the IDE's Serial Monitor before uploading.

```sh
arduino-cli compile --fqbn arduino:avr:uno firmware/masoud_uno
arduino-cli upload  --fqbn arduino:avr:uno -p COM14 firmware/masoud_uno
```

### On the ESP32

<img src="docs/masoud-wiring-esp32.svg" alt="ESP32 wiring: LCD VCC to 3V3, GND to GND, SCK to P18, MOSI to P23, LCD_CS to P5, DC to P16, RST to P17; speaker from P25 through 100 ohm to GND">

| LCD header | ESP32 pin | | Speaker | ESP32 pin |
|---|---|---|---|---|
| VCC | **3V3** (never 5V) | | wire 1 | P25 through a **100 Ω** resistor (100 to 220 Ω, never less) |
| GND | GND | | wire 2 | GND |
| SCK | P18 | | | |
| MOSI | P23 | | | |
| LCD_CS | P5 | | | |
| DC | P16 | | | |
| RST | P17 | | | |
| MISO, RAM_CS, BL | no wire | | | |

Match the pins by the labels printed on the board. The ESP32 is 3.3 V like the panel, so
no level shifter is needed (the Uno needed one for a permanent build). The sound is 8-bit PWM at
312.5 kHz on P25 with an 8 kHz sample timer. Like on the Uno, it rests at 0 V in silence, so no DC flows
through the speaker. **Louder:** a PAM8403 takes P25 through 1 kΩ on its L input, 5V/VIN and GND
for power, and the speaker on L+ and L− (never L− to GND).

At boot he checks the screen by reading its power mode back over the data line.
The Serial log (115200) prints `screen: OK (power mode 9C)`, or `NO ANSWER` with the wiring
list. `t` plays a 1.5 s test tone. GPIO 21/22 (I2C: shake sensor) and 26/27/32/33 (I2S mic)
stay free for what comes next. `masoud_live.py` finds him on the ESP32's CH340 port by itself.
Verified on the board: 50 fps, and streamed speech with 0 underruns.

```sh
arduino-cli compile --fqbn esp32:esp32:esp32 firmware/masoud_esp32
arduino-cli upload  --fqbn esp32:esp32:esp32 -p COM4 firmware/masoud_esp32
```

Stop the talker first (`python tools/masoud_live.py --stop`); it holds the port.

### The screen show

<img src="docs/masoud-show.gif" width="320" alt="The show: MASOUD title with a beating heart, plasma, the loves-me-not daisy, a tunnel, a spectrum, heart eyes dancing, warp stars, heart bursts, code rain, a sine scroller">

<img src="docs/masoud-show-scenes.png" alt="The ten scenes: title, plasma, daisy, tunnel, equalizer, dancing face, stars, hearts, matrix, scroller">

On the ESP32 he can put on a show: ten demoscene-style scenes in a loop (about 110 s), all
dancing to what comes out of his speaker. He keeps the last 256 samples he played. A 128-point FFT
turns them into 16 spectrum bands, and a jump in low-band energy counts as a beat.
In the **daisy** scene a petal falls on every other beat, "loves me... loves me not", and with 13 petals it always ends on *LOVES ME!*
In the **face** scene his own eyes dance over a tunnel, with heart eyes first and then happy eyes.

```sh
python tools/masoud_show.py                # his own beat now; "Love Me Not" as soon as it is in Downloads
python tools/masoud_show.py song.mp3       # any song file
python tools/masoud_show.py --stop         # his face again
```

`masoud_show.py` streams the music with the same protocol as his voice (music filter: 140 Hz to
3.7 kHz, compressed loud for the small speaker). With no file it plays an original 116 BPM groove
made in numpy: kick, clap, hats, pulse bass and an arpeggio over Am, F, C, G, with a small hook.
It checks Downloads, Music and Desktop for a file named *love me not* before every loop.
From Serial: `v` starts the show, `f` brings his face back, `0x02 title \n` sets the song name.
It runs at 28 to 38 fps on the board (push 18 to 26 ms at 16 MHz SPI, effects 2 to 8 ms).

**Kinetic lyrics.** A song can carry its lyrics onto the screen like a lyric video. While a line is
sung it takes the whole screen in a marker font (Segoe Print Bold, `ink_font.h`), and each word
pops in when it is sung. Every line gets one of four layouts:
- **POP**: one huge word at a time.
- **STACK**: a word per row, each row as big as it fits.
- **TILT**: the line as a tilted block.
- **SCATTER**: words thrown into a shuffled 3x3 grid at angles.

The paper and ink colors change every line. The first pair, black on light cyan, is a nod to the
1.3" OLED lyric reels that inspired it. Each line starts with a one-frame inverted flash, the newest
word shakes on the beat, and blocks shrink until every word fits. Between lines, the effect
scenes play. `tools/masoud_lyrics.py song.mp3` writes `song.lyrics.json`
next to the song (lines and word times). It uses YouTube captions saved by yt-dlp when there are
any, else faster-whisper with word timestamps: large-v3-turbo once fetched with `--fetch-model`, else small.
`masoud_show.py` weaves the lyrics into the music stream as text records. Audio bytes are never 0,
so `0x00 kind len text` is a record, with kind L = line, W = words sung, C = clear, T = title.
The board stamps each record with the sample it arrived at and shows it when the speaker reaches
that sample. Measured on the board: 9 of 9 lines on time within 0.04 s, 0 dropouts.
On this PC the music, lyrics and Whisper models live on `D:\masoud` (C: is full).
Lyrics belong to the song's authors, so they stay next to the song and are not in this repo.
Use large-v3-turbo when you can. On the test song, the small model invented 6 words in the
instrumental intro (the hint prompt leaked in), while large-v3-turbo started on the first sung word.

<img src="docs/masoud-show-lyrics.png" alt="Kinetic lyrics with made-up test lines: stacked, tilted, scattered and one-word layouts in cyan, yellow, night and plum">

`tools/show_preview.cpp` runs the same `show.h` on a PC with a fake song (`--lyrics` adds made-up test lines), and
`tools/show_sheet.py` makes the pictures above:

```sh
python -m ziglang cc -x c++ -std=c++17 -O2 -fno-exceptions -fno-rtti -fno-threadsafe-statics -DSHOW_PREVIEW -Itools -Itools/shim tools/show_preview.cpp -o show_preview.exe
show_preview.exe out && python tools/show_sheet.py out --gif docs/masoud-show.gif
```

The text font comes from `tools/make_show_font.py` (Segoe UI Black, 13 px, 1 bit).

### Preview on a PC

`emo_face.h` and `splash.h` have no Arduino code, so the same files render on a PC. The preview
writes every mood, the boot screen and a 25 fps run, and checks on every frame that the partial
redraw matches a full repaint.

```sh
pip install ziglang
python -m ziglang cc -x c++ -std=c++17 -O2 -fno-exceptions -fno-rtti -fno-threadsafe-statics -Itools/shim tools/emo_preview.cpp -o emo_preview.exe
emo_preview.exe out_dir      # frames 1283, partial-vs-full mismatches 0
```

## Next

The product moves to an ESP32-S3 with a 2" screen, I2S mic and speaker, an accelerometer for
shakes, and a Wi-Fi setup page where the owner picks Local mind (Ollama on a home computer),
Cloud mind, or Pet mode. The launch book has the parts list, prices and the 90-day plan.

The face engine started in the LCD test bench repo, `thefhiter/st7735-lcd-test`.
