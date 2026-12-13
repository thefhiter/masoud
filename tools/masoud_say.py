"""Make Masoud talk: text -> his voice -> his speakers.

    python tools/masoud_say.py "Hello! I'm Massoud"             # speak, port found automatically
    python tools/masoud_say.py "Je suis content !" --mood h     # set his face first (h = happy)
    python tools/masoud_say.py --file song.mp3                  # any audio file
    python tools/masoud_say.py "مرحبا" --preview hello.wav       # no robot: write what he'd sound like

Voices (edge-tts): Arabic letters (Derja) are read by the Tunisian voice ar-TN-HediNeural,
English and French by the multilingual voice fr-FR-RemyMultilingualNeural.
It is pitched up a little so it sounds like a small robot, band-limited for the
tiny speakers, and sent as 8-bit 8 kHz mono.

Streaming uses the same credit flow control as the arduino-sound-player project:
send 0x01, wait for OK:START, then send exactly CHUNK bytes per 0x06 credit.
Needs: pip install edge-tts pyserial, and ffmpeg on PATH.
"""
import argparse
import asyncio
import subprocess
import sys
import tempfile
import time
import wave
from pathlib import Path

import serial
from serial.tools import list_ports

RATE, CHUNK, BAUD = 8000, 32, 115200      # v1 (Uno, first ESP32 firmware)
# What the robot plays. v1: 8 kHz 8-bit linear at 115200 baud: telephone sound, every syllable
# squashed loud. v2 (ESP32 firmware since 2026-12-13): 16 kHz mu-law at 921600 baud: twice the
# bandwidth (the "s", "sh", "f" come back), 8-bit mu-law codes (telephone companding, about 13 bits
# of quality from 8), played through 10-bit PWM, with gentle compression: a natural voice.
FORMATS = {"v1": (8000, "u8", 115200), "v2": (16000, "mulaw", 921600)}
FILTERS = {
    "v1": ["highpass=f=300", "lowpass=f=3400",   # what 28 mm speakers can play; squashed loud (avg 34/127)
           "dynaudnorm=f=75:g=5:p=0.95:m=30",
           "acompressor=threshold=-40dB:ratio=20:attack=1:release=40:makeup=24",
           "volume=6", "alimiter=limit=0.98:attack=1:release=20:level=false"],
    # measured on a Derja line: avg level 15.7/128 (v1: 20.9, 2.5 dB louder), crest 4.5 (v1: 3.6,
    # squashed flat), ratio 5 with a 5 ms attack instead of 20 with 1 ms: no pumping, no grit
    "v2": ["highpass=f=150", "lowpass=f=7000",   # a real speaker: keep the body and the hiss sounds
           "acompressor=threshold=-32dB:ratio=5:attack=5:release=80:makeup=14",
           "dynaudnorm=f=120:g=7:p=0.95:m=15", "volume=2.2", "alimiter=limit=0.96:attack=2:release=40:level=false"],
}
START, CREDIT, WHO = b"\x01", b"\x06", b"\x05"
VOICE = "fr-FR-RemyMultilingualNeural"   # English and French
AR_VOICE = "ar-TN-HediNeural"           # Derja and Arabic: the Tunisian voice


def tts(text, voice, out, rate="+0%", pitch="+0Hz", tries=2):
    """rate / pitch: the voice's own prosody, e.g. "+12%" and "+28Hz" (how a mood sounds).
    Each try has a hard time limit: once the voice service's connection stalled mid-answer and
    edge-tts waited on it forever, so every later answer queued silently behind it (2026-12-13,
    "he's not talking anymore"). A stall is tried again once, then it raises TimeoutError."""
    import edge_tts
    limit = 20 + len(text) / 20               # a normal line takes ~3 s; 500 characters get 45 s
    for i in range(tries):
        try:
            asyncio.run(asyncio.wait_for(
                edge_tts.Communicate(text, voice, rate=rate, pitch=pitch).save(str(out)), limit))
            return
        except TimeoutError:
            if i == tries - 1:
                raise TimeoutError(f"the voice service did not answer in {limit:.0f} s") from None


def ulaw_encode(x):
    """Float samples (-1..1) -> G.711 mu-law bytes."""
    import numpy as np
    s = np.clip(np.round(np.asarray(x, np.float64) * 32767), -32768, 32767).astype(np.int32)
    sign = (s < 0).astype(np.int32) << 7
    s = np.minimum(np.abs(s), 32635) + 0x84
    exp = np.clip(np.floor(np.log2(s)).astype(np.int32) - 7, 0, 7)
    mant = (s >> (exp + 3)) & 0x0F
    return (~(sign | (exp << 4) | mant) & 0xFF).astype(np.uint8).tobytes()


def ulaw_decode(data):
    """G.711 mu-law bytes -> float samples (the firmware does the same with a table)."""
    import numpy as np
    u = ~np.frombuffer(data, np.uint8).astype(np.int32) & 0xFF
    t = (((u & 0x0F) << 3) + 0x84) << ((u & 0x70) >> 4)
    return np.where(u & 0x80, 0x84 - t, t - 0x84).astype(np.float32) / 32768


def render(path, pitch=1.0, extra=None, gain=1.0, fmt="v2", filters=None):
    """Any audio file ffmpeg reads -> what the robot plays in format fmt (see FORMATS):
    pitch-shifted, a mood effect, filtered, 20 ms fades, gain (a soft mood)."""
    import numpy as np
    rate, codec, _ = FORMATS[fmt]
    chain = []
    if pitch != 1.0:   # higher voice, same speed
        chain += [f"asetrate=24000*{pitch}", "aresample=24000", f"atempo={1 / pitch:.4f}"]
    if extra:          # a mood's effect, e.g. the dizzy wobble
        chain.append(extra)
    chain += filters or FILTERS[fmt]
    cmd = ["ffmpeg", "-loglevel", "error", "-i", str(path), "-af", ",".join(chain),
           "-ar", str(rate), "-ac", "1", "-f", "f32le", "-"]
    x = np.frombuffer(subprocess.run(cmd, capture_output=True, check=True).stdout, np.float32).copy()
    fade = min(len(x), rate // 50)                     # 20 ms fades: no click at either end
    if fade:
        ramp = np.linspace(0, 1, fade, dtype=np.float32)
        x[:fade] *= ramp
        x[-fade:] *= ramp[::-1]
    x = np.clip(x * gain, -1, 1)
    if codec == "mulaw":
        return ulaw_encode(x)
    return np.clip(np.round(128 + x * 127), 0, 255).astype(np.uint8).tobytes()


def decode(data, fmt):
    """What the robot plays, back to float samples (previews, tests)."""
    import numpy as np
    if FORMATS[fmt][1] == "mulaw":
        return ulaw_decode(data)
    return (np.frombuffer(data, np.uint8).astype(np.float32) - 128) / 128


def to_u8(path, pitch, extra=None):
    """v1: 8 kHz unsigned 8-bit, squashed loud (the Uno and the first ESP32 firmware)."""
    return render(path, pitch, extra, fmt="v1")


def write_wav(data, path, fmt="v1"):
    import numpy as np
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        if fmt == "v1":
            w.setsampwidth(1)        # 8-bit WAV is unsigned, same as the robot
            w.setframerate(RATE)
            w.writeframes(data)
        else:
            w.setsampwidth(2)
            w.setframerate(FORMATS[fmt][0])
            w.writeframes((decode(data, fmt) * 32767).astype("<i2").tobytes())


def open_port(name, baud=BAUD):
    s = serial.Serial()
    s.port, s.baudrate, s.timeout = name, baud, 0.05
    s.dtr = False                # don't pulse reset: Masoud keeps his face and mood
    s.rts = False
    s.open()
    return s


def _ask_who(name, fmt, wait_boot):
    """Open name at fmt's baud rate and ask who it is -> the open port (with .fmt) or None."""
    try:
        s = open_port(name, FORMATS[fmt][2])
    except (serial.SerialException, OSError):
        return None
    s.reset_input_buffer()
    s.write(WHO)
    deadline, buf = time.time() + 1.0, b""
    while time.time() < deadline:
        buf += s.read(64)
        if b"MASOUD" in buf:
            s.fmt = "v2" if b"MASOUD v2" in buf else "v1"
            return s
    if wait_boot:                # a fresh reset: wait out the bootloader and the splash
        time.sleep(4)
        s.write(WHO)
        buf = s.read(256)
        if b"MASOUD" in buf:
            s.fmt = "v2" if b"MASOUD v2" in buf else "v1"
            return s
    s.close()
    return None


def find_masoud(preferred=None):
    """His port, with .fmt = the sound format his firmware plays (v2 at 921600 baud, else v1)."""
    ports = [preferred] if preferred else [p.device for p in list_ports.comports()]
    for name in ports:
        for fmt in ("v2", "v1"):
            s = _ask_who(name, fmt, bool(preferred) and fmt == "v1")
            if s:
                return s
    sys.exit("Masoud not found. Is he plugged in, and the Serial Monitor closed?")


def read_line(s, want, timeout):
    deadline, buf = time.time() + timeout, b""
    while time.time() < deadline:
        buf += s.read(64)
        if want in buf:
            return buf
    return buf


NO_ZERO = bytes([1]) + bytes(range(1, 256))   # audio never uses byte 0: on the ESP32 it starts a text record


def stream(s, data, raw=False):
    """Send audio with the credit flow control. raw=True: data is already clean (no zero audio
    bytes) and may carry text records (0x00 kind len text), e.g. lyrics from masoud_show.py."""
    if not raw:
        data = data.translate(NO_ZERO)
    s.reset_input_buffer()
    s.write(START)
    got = read_line(s, b"OK:START", 2.0)
    if b"OK:START" not in got:
        sys.exit("Masoud did not start the stream (busy streaming already?)")
    credits = got.split(b"OK:START", 1)[1].count(CREDIT)
    pos, t0 = 0, time.time()
    while pos < len(data):
        credits += s.read(max(1, s.in_waiting)).count(CREDIT)
        while credits and pos < len(data):
            s.write(data[pos:pos + CHUNK])
            pos += CHUNK
            credits -= 1
    tail = read_line(s, b"OK:IDLE", 3.0)
    under = tail.split(b"OK:IDLE:", 1)[1].split(b"\r")[0].decode(errors="ignore") if b"OK:IDLE:" in tail else "?"
    print(f"spoke {len(data) / FORMATS[getattr(s, 'fmt', 'v1')][0]:.1f} s in {time.time() - t0:.1f} s, underruns: {under}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("text", nargs="?", help="what Masoud says (English, French or Arabic)")
    ap.add_argument("--file", help="play an audio file instead of speaking text")
    ap.add_argument("--mood", help="face to show first: n h s a u z l ? d")
    ap.add_argument("--voice", help="edge-tts voice (default: Tunisian Hedi for Arabic letters, Remy otherwise)")
    ap.add_argument("--pitch", type=float, default=1.12, help="1.0 = natural voice")
    ap.add_argument("--port", help="COM port (found automatically otherwise)")
    ap.add_argument("--preview", help="write a WAV of what he'd say instead of sending it")
    ap.add_argument("--fmt", default="v2", choices=tuple(FORMATS), help="with --preview: v2 (16 kHz) or v1 (8 kHz)")
    args = ap.parse_args()
    if not args.text and not args.file:
        ap.error("give some text or --file")

    voice = args.voice or (AR_VOICE if args.text and any("؀" <= c <= "ۿ" for c in args.text) else VOICE)
    with tempfile.TemporaryDirectory() as tmp:
        src = Path(args.file) if args.file else Path(tmp) / "say.mp3"
        if not args.file:
            tts(args.text, voice, src)
        s = None if args.preview else find_masoud(args.port)
        fmt = s.fmt if s else args.fmt
        data = render(src, 1.0 if args.file else args.pitch, fmt=fmt)

    if args.preview:
        write_wav(data, args.preview, fmt)
        print(f"wrote {args.preview}: {len(data) / FORMATS[fmt][0]:.1f} s, format {fmt}")
        return
    try:
        if args.mood:
            s.write(args.mood[:1].encode())
            time.sleep(0.15)
        stream(s, data)
    finally:
        s.close()


if __name__ == "__main__":
    main()
