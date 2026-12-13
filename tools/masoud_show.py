"""Masoud's screen show with music: effects on his screen that dance to what he plays.

    python tools/masoud_show.py                    # his own beat now, "Love Me Not" as soon as it is on this PC
    python tools/masoud_show.py song.mp3           # any song file (mp3, m4a, webm, wav...)
    python tools/masoud_show.py --beat-wav beat.wav    # write his beat to a WAV to hear it on the PC
    python tools/masoud_show.py --stop             # face back, show off

The show runs on the robot (firmware/masoud_esp32/show.h): 'v' starts it,
0x02 + title + newline names the song, 'f' brings his face back. This script
plays the music through his speaker with the same streaming as his voice,
and the effects follow the beat and the spectrum of what he plays.

With no file given it looks for "Love Me Not" (any file whose name has
love-me-not in it) in Downloads, Music and Desktop, every loop. Until it is
there he plays his own beat: an original 116 BPM groove made right here
(kick, clap, hats, bass, arpeggio in A minor), so there is nothing to wait for.

His talker (masoud_live.py) holds the same USB port, so it is stopped while
the show plays and started again afterwards. Ctrl+C ends the show.
"""
import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import unicodedata
import wave
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import masoud_home as mh  # noqa: E402  (first: his temp folder)
import masoud_say as ms  # noqa: E402

RATE = 16000          # his beat is made at this rate; what he plays follows his firmware's format
HOME = mh.HOME                 # MASOUD_HOME, else %LOCALAPPDATA%\masoud (masoud_home.py)
SONG = re.compile(r"love[\s_\-.]*me[\s_\-.]*not", re.I)
AUDIO = {".mp3", ".m4a", ".webm", ".opus", ".wav", ".ogg", ".flac", ".mp4", ".aac"}
MUSIC = Path(os.environ.get("MASOUD_MUSIC") or ("D:/masoud/music" if Path("D:/").exists() else HOME / "music"))   # big files on D:, C: is full
WATCH = [MUSIC, Path.home() / "Downloads", Path.home() / "Music", Path.home() / "Desktop", Path.home() / "OneDrive" / "Music"]
LYRICS_TOOL = Path(__file__).with_name("masoud_lyrics.py")
# Music, not speech: keep more of the low end the speaker can play and squeeze it loud.
MUSIC_V2 = ["highpass=f=90", "lowpass=f=7500", "acompressor=threshold=-24dB:ratio=4:attack=5:release=100:makeup=8",
            "dynaudnorm=f=150:g=7:p=0.95", "volume=1.8", "alimiter=limit=0.96:attack=2:release=40:level=false"]
MUSIC_FILTER = ("highpass=f=140,lowpass=f=3700,"
                "acompressor=threshold=-26dB:ratio=6:attack=3:release=80:makeup=12,"
                "dynaudnorm=f=120:g=5:p=0.95,volume=1.9,alimiter=limit=0.96:attack=2:release=30:level=false")


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


# ---- his own beat ---------------------------------------------------------------

def make_beat(bars=16, bpm=116, seed=7):
    """An original groove: four-on-the-floor kick, claps on 2 and 4, off-beat hats,
    an eighth-note pulse bass and a sixteenth arpeggio over Am - F - C - G."""
    rng = np.random.default_rng(seed)
    beat = 60.0 / bpm
    n = int(bars * 4 * beat * RATE)
    drums, mel = np.zeros(n), np.zeros(n)
    duck = np.ones(n)                         # the kick pushes the bass and arpeggio down: the pump

    def place(sig, t, gain=1.0, bus=None):
        bus = drums if bus is None else bus
        i = int(t * RATE)
        j = min(n, i + len(sig))
        if i < n:
            bus[i:j] += gain * sig[:j - i]

    tt = np.arange(int(0.3 * RATE)) / RATE
    kick = np.sin(2 * np.pi * np.cumsum(90 + 170 * np.exp(-tt * 28)) / RATE) * np.exp(-tt * 11)
    kick[:40] += rng.uniform(-0.6, 0.6, 40) * np.linspace(1, 0, 40)        # the click the small speaker can play
    tc = np.arange(int(0.18 * RATE)) / RATE
    noise = rng.uniform(-1, 1, len(tc))
    clap = np.diff(noise, prepend=0) * np.exp(-tc * 22) * 0.55 + np.sin(2 * np.pi * 210 * tc) * np.exp(-tc * 30) * 0.3
    th = np.arange(int(0.05 * RATE)) / RATE
    hat = np.diff(np.diff(rng.uniform(-1, 1, len(th) + 2))) * np.exp(-th * 90) * 0.2
    open_hat = np.diff(np.diff(rng.uniform(-1, 1, int(0.2 * RATE) + 2))) * np.exp(-np.arange(int(0.2 * RATE)) / RATE * 14) * 0.15

    chords = [(220.0, [440.0, 523.25, 659.25, 880.0]),     # Am
              (174.61, [349.23, 440.0, 523.25, 698.46]),   # F
              (261.63, [523.25, 659.25, 783.99, 1046.5]),  # C
              (196.0, [392.0, 493.88, 587.33, 783.99])]    # G
    arp_order = [0, 1, 2, 3, 2, 1, 2, 3, 0, 2, 1, 3, 2, 1, 0, 1]
    hook = [659.25, 0, 587.33, 523.25, 0, 523.25, 587.33, 659.25]   # bars 9-16, one note per beat pair

    for b in range(bars):
        root, tones = chords[b % 4]
        bar_t = b * 4 * beat
        full = b >= 4
        for q in range(4):
            t = bar_t + q * beat
            place(kick, t, 0.95)
            k0 = int(t * RATE)
            env = 1 - 0.55 * np.exp(-np.arange(int(0.25 * RATE)) / RATE * 9)
            duck[k0:k0 + len(env)] = np.minimum(duck[k0:k0 + len(env)], env[:max(0, min(len(env), n - k0))])
            if q in (1, 3) and full:
                place(clap, t, 0.8)
            place(open_hat if (q == 3 and b % 2) else hat, t + beat / 2, 1.0)
        if full:                                              # pulse bass, eighth notes
            for e in range(8):
                t = bar_t + e * beat / 2
                d = np.arange(int(beat / 2 * RATE * 0.9)) / RATE
                f = root * (2 if e in (3, 7) else 1)
                sq = np.sign(np.sin(2 * np.pi * f * d)) * 0.5 + np.sin(2 * np.pi * f * 2 * d) * 0.2
                place(sq * np.exp(-d * 7) * 0.32, t, bus=mel)
        for s in range(16):                                   # arpeggio, sixteenth notes
            t = bar_t + s * beat / 4
            f = tones[arp_order[s]]
            d = np.arange(int(beat / 4 * RATE)) / RATE
            tri = 2 * np.abs(2 * ((f * d) % 1) - 1) - 1
            place(tri * np.exp(-d * 14) * (0.22 if full else 0.3), t, bus=mel)
        if b >= 8:                                            # a little hook on top
            for i, f in enumerate(hook):
                if not f:
                    continue
                d = np.arange(int(beat * 0.45 * RATE)) / RATE
                vib = np.sin(2 * np.pi * (f * d + 0.002 * np.sin(2 * np.pi * 6 * d)))
                place(vib * np.exp(-d * 5) * 0.28, bar_t + i * beat / 2, bus=mel)
    mix = drums + mel * duck
    mix = np.tanh(mix * 1.6)
    return mix / max(1e-6, np.max(np.abs(mix))) * 0.95


def write_wav16(x, path):
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes((np.clip(x, -1, 1) * 32767).astype("<i2").tobytes())


def music(path, fmt):
    """Any audio file -> what his firmware plays (fmt), made loud for his speaker, no zero bytes."""
    return ms.render(path, 1.0, fmt=fmt, filters=MUSIC_V2 if fmt == "v2" else MUSIC_FILTER.split(",")).translate(ms.NO_ZERO)


def music_u8(path):
    """Any audio file -> 8 kHz unsigned 8-bit mono, made loud for his small speaker (v1)."""
    cmd = ["ffmpeg", "-loglevel", "error", "-i", str(path), "-af", MUSIC_FILTER,
           "-ar", str(RATE), "-ac", "1", "-f", "u8", "-"]
    data = bytearray(subprocess.run(cmd, capture_output=True, check=True).stdout.translate(ms.NO_ZERO))
    for i in range(min(len(data), 400)):                    # 50 ms fades, no click
        k = i / 400
        data[i] = int(128 + (data[i] - 128) * k)
        data[-1 - i] = int(128 + (data[-1 - i] - 128) * k)
    return bytes(data).translate(ms.NO_ZERO)


# ---- lyrics -----------------------------------------------------------------------------

def ascii_text(s):
    """What his font can draw: plain ASCII, curly quotes straightened."""
    s = s.translate({0x2018: "'", 0x2019: "'", 0x201C: '"', 0x201D: '"'})
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode()
    return re.sub(r"\s+", " ", s).strip()


def record(kind, text=""):
    t = ascii_text(text).encode()[:63]
    return b"\x00" + kind.encode() + bytes([len(t)]) + t


def with_lyrics(data, lines, rate=8000):
    """Weave lyric cues into the audio at the samples where they are sung: a line when it
    starts, how many words are sung as each word starts, a clear after a line when a long gap follows."""
    cues = []
    for i, ln in enumerate(lines):
        cues.append((ln["t"], 0, record("L", ln["text"])))
        for k, (t, _) in enumerate(ln.get("words", [])):
            cues.append((t, 1, record("W", str(k + 1))))
        nxt = lines[i + 1]["t"] if i + 1 < len(lines) else ln["e"] + 99
        if nxt - ln["e"] > 2.0:
            cues.append((ln["e"] + 0.8, 2, record("C")))
    out, pos = bytearray(), 0
    for t, _, rec in sorted(cues):
        at = max(pos, min(len(data), int(t * rate)))
        out += data[pos:at] + rec
        pos = at
    return bytes(out + data[pos:])


def lyrics_for(song):
    """The song's timed lyrics, if made already; else start making them for the next loop."""
    path = song.with_suffix(".lyrics.json")
    if path.exists():
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except ValueError:
            return None
    flag = song.with_suffix(".lyrics.making")
    if not flag.exists():
        flag.write_text(time.ctime())
        log(f"making the lyrics of {song.name} in the background (a few minutes)")
        subprocess.Popen([sys.executable.replace("pythonw", "python"), str(LYRICS_TOOL), str(song)],
                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    return None


def beat_audio(fmt):
    with tempfile.TemporaryDirectory() as tmp:
        wav = Path(tmp) / "beat.wav"
        write_wav16(make_beat(), wav)
        return music(wav, fmt)


# ---- finding the song ---------------------------------------------------------------

def find_song():
    hits = []
    for d in WATCH:
        try:
            for f in d.iterdir():
                if f.is_file() and f.suffix.lower() in AUDIO and SONG.search(f.stem) and f.stat().st_size > 100_000:
                    hits.append(f)
        except OSError:
            continue
    return max(hits, key=lambda f: f.stat().st_mtime) if hits else None


# ---- the robot ------------------------------------------------------------------------

def talker_running():
    try:
        import masoud_live as ml
        return bool(ml.running_pid())
    except Exception:
        return False


def stop_talker():
    import masoud_live as ml
    if ml.running_pid():
        ml.stop()
        time.sleep(1)
        return True
    return False


def start_talker():
    import masoud_live as ml
    if ml.STARTUP.exists() and not ml.running_pid():
        os.startfile(str(ml.STARTUP))
        log("his talker is back on")


def set_title(port, text):
    port.write(b"\x02" + text.encode("ascii", "replace")[:38] + b"\n")
    time.sleep(0.1)


def show(args):
    was_talking = stop_talker()
    port = ms.find_masoud(args.port)
    log(f"Masoud found on {port.port}: show on")
    port.write(b"v")
    time.sleep(0.3)
    beat = None
    try:
        while True:
            song = Path(args.song) if args.song else find_song()
            if song:
                title = args.title or ("LOVE ME NOT" if SONG.search(song.stem) else song.stem[:38])
                lines = None if args.no_lyrics else lyrics_for(song)
                log(f"playing {song.name}" + (f" with {len(lines)} lyric lines" if lines else ""))
                data = music(song, port.fmt)
                if lines:
                    data = with_lyrics(data, lines, ms.FORMATS[port.fmt][0])
            else:
                title = "MASOUD BEAT"
                if beat is None:
                    log("no Love Me Not on this PC yet: his own beat until it shows up in Downloads")
                    beat = beat_audio(port.fmt)
                data = beat
            set_title(port, title)
            ms.stream(port, data, raw=True)
            if args.once:
                break
    except KeyboardInterrupt:
        log("show stopped")
    finally:
        try:
            time.sleep(0.4)                   # let a cut stream end on the robot first
            if not args.keep:
                port.write(b"f")
            port.close()
        except Exception:
            pass
        if was_talking or args.talk_after:
            start_talker()


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("song", nargs="?", help="a song file (default: Love Me Not when found, else his beat)")
    ap.add_argument("--title", help="what the screen writes as the song's name")
    ap.add_argument("--port", help="COM port (found automatically otherwise)")
    ap.add_argument("--once", action="store_true", help="play once instead of looping")
    ap.add_argument("--keep", action="store_true", help="leave the show on the screen afterwards")
    ap.add_argument("--talk-after", action="store_true", help="start his talker afterwards")
    ap.add_argument("--no-lyrics", action="store_true", help="no karaoke lines on the screen")
    ap.add_argument("--beat-wav", help="write his beat to this WAV (16-bit, 8 kHz) and stop")
    ap.add_argument("--stop", action="store_true", help="show off, face back")
    args = ap.parse_args()
    if sys.stdout is None or not hasattr(sys.stdout, "write"):     # pythonw: log to a file
        HOME.mkdir(parents=True, exist_ok=True)
        sys.stdout = sys.stderr = open(HOME / "show.log", "a", encoding="utf-8", buffering=1)
    if args.beat_wav:
        write_wav16(make_beat(), args.beat_wav)
        print(f"wrote {args.beat_wav}")
        return
    if args.stop:
        port = ms.find_masoud(args.port)
        port.write(b"f")
        port.close()
        return
    show(args)


if __name__ == "__main__":
    main()
