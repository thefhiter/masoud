"""The talker's side of his learned voice: he talks the way YOU talk, learned from your voice.

masoud_voicelab.py runs the voice model in its own Python (torch); this module starts it, keeps
it learning from your Teach recordings, and asks it for his lines:

  - learn(): every recording you keep on the Teach page (its sound, not its transcript) teaches
    his way of talking; the situation you recorded it for picks the mood it teaches.
  - speak(): his answer in his voice, said your way. A phrase you taught that he uses as a whole
    sentence is not re-generated at all: he plays YOUR recording of it, turned into his voice.
  - echo(): one of your recordings said back in his voice, exactly as you said it.

Settings (mind.json): "voice": "learned" (default, once he learned from you) or "hedi" (the old
Tunisian edge-tts voice); "timbre": "masoud" (his voice) or "owner" (your own voice).
"""
import hashlib
import json
import os
import re
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

import masoud_home as mh

HOME = mh.HOME
URL = "http://127.0.0.1:8767"
SERVER = Path(__file__).with_name("masoud_voicelab.py")
CLIPS = HOME / "teach"
MASOUD_REF = HOME / "masoud_voice_ref.wav"      # his usual voice, for his timbre
LOG = HOME / "voicelab.log"
REF_TEXT = ("أهلا بيك، أنا مسعود. شنوّة أحوالك اليوم؟ إن شاء الله لاباس. نحبّ نحكي معاك شوية على النهار "
            "متاعك، وعلى الحاجات اللي تفرّحك. توّا نسمعك، قولّي شنوّة في بالك.")
# The situations on the Teach page and the mood each one teaches (anything else: everyday talk)
CONCEPT_MOOD = {
    "Say hi to a friend you haven't seen in a while": "h", "Say you're really tired": "z",
    "Say that's too expensive": "u", "Say \"that's great!\"": "h", "Say \"no way!\"": "u",
    "Say you didn't understand": "?", "Ask someone to say it again": "?", "Say \"don't worry\"": "l",
    "Say \"let's go\"": "h", "Say you're bored": "z", "Say you're happy for them": "h",
    "Tease a friend, kindly": "h", "Say \"I'm kidding\"": "h", "Tell someone to stop talking": "a",
    "Say good night": "l", "Celebrate good news": "h", "Comfort someone who is sad": "s",
    "Say you love it": "l", "Say you don't like it": "a", "Say \"enough!\"": "a", "Ask \"what's wrong?\"": "?",
}
TASHKEEL = re.compile("[ً-ٰٟـ]")
# Time budget per line (see budget()). On this PC's 2-core CPU his learned voice takes about 3.5x
# the line's length when the PC is idle (a 41-letter line: 4.7 s of speech in ~16 s), much more when
# it is busy; ~0.115 s of speech per letter. Past the budget Hedi says it, so he is never silent.
SAY_BASE, SAY_PER_CHAR, SAY_MAX = 10.0, 0.5, 60.0
CLAUSE = re.compile(r"[^.!?؟،,…:;\n]+[.!?؟،,…:;\n]*")


def settings():
    try:
        return json.loads((HOME / "mind.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def set_settings(**kv):
    s = settings()
    s.update({k: v for k, v in kv.items() if v is not None})
    (HOME / "mind.json").write_text(json.dumps(s, ensure_ascii=False, indent=2), encoding="utf-8")


def python():
    """The Python that has torch + chatterbox-tts (its own venv), or None when not installed."""
    for p in (os.environ.get("MASOUD_VOICELAB_PY"), settings().get("voicelab_python"),
              HOME.parent / "voicelab" / "venv" / "Scripts" / "python.exe",
              HOME / "voicelab" / "venv" / "Scripts" / "python.exe"):
        if p and Path(p).is_file():
            return str(p)
    return None


def hf_home():
    """Where the voice model is downloaded (never the full system drive if his home is elsewhere)."""
    if os.environ.get("HF_HOME"):
        return os.environ["HF_HOME"]
    for p in (HOME.parent / "models" / "hf", HOME / "models" / "hf"):
        if p.is_dir():
            return str(p)
    return str(HOME / "models" / "hf")


def budget(text):
    """Seconds the learned voice may take for text before Hedi says it instead."""
    return min(SAY_MAX, SAY_BASE + SAY_PER_CHAR * len(text))


MIN_FREE_GB = 2.5      # his voice server holds ~1.5-2 GB (lean load: no torch transformer, decoder memory-mapped)


def commit_free_gb():
    """Memory Windows can still hand out (RAM + page file), in GB."""
    import ctypes

    class MS(ctypes.Structure):
        _fields_ = ([("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong)]
                    + [(n, ctypes.c_ulonglong) for n in ("ullTotalPhys", "ullAvailPhys", "ullTotalPageFile",
                                                         "ullAvailPageFile", "ullTotalVirtual", "ullAvailVirtual",
                                                         "ullAvailExtendedVirtual")])
    if os.name != "nt":
        return 99.0
    m = MS()
    m.dwLength = ctypes.sizeof(m)
    ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
    return m.ullAvailPageFile / 1e9


def bare(text):
    """A phrase as compared: no vowel marks, punctuation or spacing differences, one way to write each letter."""
    t = TASHKEEL.sub("", text or "")
    t = re.sub("[أإآٱ]", "ا", t).replace("ى", "ي").replace("ة", "ه")
    return re.sub(r"[^ء-ي0-9a-z]+", " ", t.lower()).strip()


class Lab:
    def __init__(self, log=print):
        self.log = log
        self.proc = None
        self.learning = False
        self.health, self.health_t = {}, 0.0
        self.blocked = None             # why it could not start (memory), for the Teach page
        self._learn_again = False
        self._lock = threading.Lock()

    # ---- the server ----

    def installed(self):
        return python() is not None

    def start(self):
        """Start the voice server (it loads the model in the background, ~1 min), if there is room."""
        if not self.installed() or self.alive():
            return
        free = commit_free_gb()
        if free < MIN_FREE_GB:          # C: is full, so Windows can't grow its page file: never starve other programs
            self.blocked = (f"not enough free memory ({free:.1f} GB free, he needs about {MIN_FREE_GB:.1f} GB): "
                            "close a big program and switch him on again")
            self.log(f"  his learned voice: {self.blocked}")
            return
        self.blocked = None
        env = dict(os.environ, HF_HOME=hf_home(), MASOUD_HOME=str(HOME), PYTHONIOENCODING="utf-8")
        # Normal priority, not below: with other programs keeping the CPU busy, a below-normal voice server
        # got 9 s of CPU in 2 minutes and never finished loading. The talker runs above normal: streaming
        # to the robot still comes first.
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        out = open(LOG, "a", encoding="utf-8")
        self.proc = subprocess.Popen([python(), "-I", "-X", "utf8", str(SERVER), "--serve", "--parent", str(os.getpid())],
                                     cwd=str(SERVER.parent), env=env, stdout=out, stderr=subprocess.STDOUT,
                                     creationflags=flags)
        # -I: the venv's Python reads only its own packages (the server adds the tools folder itself)
        self.log("  his learned voice is starting (loading the model)")

    def alive(self):
        return self.proc is not None and self.proc.poll() is None or bool(self.status().get("ready"))

    def status(self, timeout=2.0):
        try:
            with urllib.request.urlopen(URL + "/health", timeout=timeout) as r:
                self.health = json.loads(r.read())
        except (OSError, ValueError):
            self.health = {}
        self.health_t = time.time()
        return self.health

    def _post(self, path, body, timeout):
        req = urllib.request.Request(URL + path, json.dumps(body).encode(), {"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.read(), r.headers.get("Content-Type", "")
        except urllib.error.HTTPError as e:
            try:
                msg = json.loads(e.read()).get("error")
            except ValueError:
                msg = None
            raise RuntimeError(msg or f"voice server {e.code}") from None

    # ---- what he learned ----

    def learned(self):
        return (self.health or {}).get("learned") or {}

    def on(self):
        """Talk with the learned voice? (chosen, ready, and he has learned from you)"""
        if not self.installed() or settings().get("voice", "learned") != "learned":
            return False
        st = self.health if time.time() - self.health_t < 3 else self.status()
        return bool(st.get("ready") and (st.get("learned") or {}).get("clips"))

    def version(self):
        return str(self.learned().get("version", "0"))

    def masoud_ref(self):
        """A clip of his usual voice (Tunisian edge-tts Hedi): what he sounds like."""
        if not MASOUD_REF.exists():
            import masoud_say as ms
            mp3 = mh.TMP / "masoud_ref.mp3"
            ms.tts(REF_TEXT, ms.AR_VOICE, mp3)
            subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-i", str(mp3), "-ar", "24000", "-ac", "1", str(MASOUD_REF)],
                           check=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            mp3.unlink(missing_ok=True)
        return MASOUD_REF

    def recordings(self):
        """Your kept Teach recordings, newest first: [{"id", "path", "mood", "text"}]."""
        import masoud_teach as mt
        out = []
        for e in mt.entries():
            p = CLIPS / f"{e['id']}.wav"
            if p.exists():
                out.append({"id": e["id"], "path": str(p), "text": e.get("text", ""),
                            "mood": CONCEPT_MOOD.get(e.get("concept", ""), "n")})
        return out

    def learn(self):
        """Learn your way of talking again from all your recordings (in the background)."""
        with self._lock:
            if self.learning:
                self._learn_again = True
                return
            self.learning = True
        threading.Thread(target=self._learn, daemon=True).start()

    def _learn(self):
        try:
            while True:
                self._learn_again = False
                for _ in range(240):                    # the model may still be loading
                    if self.status().get("ready"):
                        break
                    if self.status().get("error") or not self.alive():
                        return
                    time.sleep(1)
                recs = self.recordings()
                timbre = settings().get("timbre", "masoud")
                if recs:
                    self._post("/learn", {"clips": [{"path": r["path"], "mood": r["mood"]} for r in recs],
                                          "masoud": str(self.masoud_ref()), "timbre": timbre}, 300)
                else:
                    self._post("/forget", {}, 30)
                st = self.status()
                n = st.get("learned", {}).get("clips", 0)
                self.log(f"  learned your way of talking from {n} recordings" if n else "  no recordings: Hedi's voice")
                for r in recs:                         # your phrases in his voice, ready to play
                    self.echo_file(r["id"])
                if not self._learn_again:
                    return
        except Exception as e:
            self.log(f"  (could not learn your voice: {e})")
        finally:
            self.learning = False

    def echo_file(self, rid):
        """Your recording rid said in his voice (your own recording when his timbre is yours)."""
        src = CLIPS / f"{rid}.wav"
        timbre = settings().get("timbre", "masoud")
        if timbre == "owner":
            return src if src.exists() else None
        out = CLIPS / f"{rid}.masoud.wav"
        if out.exists():
            return out
        if not src.exists():
            return None
        data, _ = self._post("/echo", {"path": str(src)}, 120)
        out.write_bytes(data)
        return out

    # ---- talking ----

    def say_wav(self, text, mood="n"):
        """One generated part. It has a hard time budget (the server stops working at it, the
        talker stops waiting a little after): a stuck voice must never freeze his voice thread."""
        deadline = budget(text)
        data, _ = self._post("/say", {"text": text, "mood": mood, "deadline": deadline}, deadline + 15)
        return data

    def speak(self, text, mood, out):
        """His line, your way, as a 24 kHz WAV at out -> what each part was ("say" / "clip").
        A phrase you taught, used as a whole sentence, is your own recording in his voice;
        the rest is generated the way you talk."""
        import numpy as np
        owner = settings().get("timbre") == "owner"
        phrases = {}
        for r in self.recordings():
            b = bare(r["text"])
            if b and b not in phrases and (owner or (CLIPS / f"{r['id']}.masoud.wav").exists()):
                phrases[b] = r["id"]
        parts = []                                 # [["say", text] | ["clip", id]]
        for clause in CLAUSE.findall(text) or [text]:
            rid = phrases.get(bare(clause))
            if rid:
                parts.append(["clip", rid])
            elif clause.strip():
                if parts and parts[-1][0] == "say":
                    parts[-1][1] += " " + clause.strip()
                else:
                    parts.append(["say", clause.strip()])
        audio, gap = [], np.zeros(int(24000 * 0.14), np.float32)
        for kind, what in parts:
            x = read_wav(self.echo_file(what), 24000) if kind == "clip" else read_wav(self.say_wav(what, mood), 24000)
            x = trim(x, 24000)
            if len(x):
                audio += [gap, x] if audio else [x]
        if not audio:
            raise RuntimeError("no sound came out")
        write_wav(out, np.concatenate(audio), 24000)
        return [k for k, _ in parts]


def trim(x, sr):
    """Cut the silence before and after (20 ms frames, -26 dB below the loudest)."""
    import numpy as np
    hop = sr // 50
    n = len(x) // hop
    if n < 3:
        return x
    rms = np.sqrt(np.mean(x[: n * hop].reshape(n, hop) ** 2, axis=1))
    on = np.nonzero(rms > max(rms.max() * 0.05, 1e-4))[0]
    if not len(on):
        return x[:0]
    return x[max(0, on[0] - 2) * hop: min(n, on[-1] + 6) * hop]


def read_wav(src, sr):
    """A WAV (path or bytes) -> float samples at sr."""
    import io
    import wave
    import numpy as np
    if src is None:
        return np.zeros(0, np.float32)
    f = io.BytesIO(src) if isinstance(src, (bytes, bytearray)) else open(src, "rb")
    with f, wave.open(f, "rb") as w:
        rate, n, width, ch = w.getframerate(), w.getnframes(), w.getsampwidth(), w.getnchannels()
        x = np.frombuffer(w.readframes(n), "<i2" if width == 2 else np.uint8).astype(np.float32)
    x = x / 32768 if width == 2 else (x - 128) / 128
    if ch == 2:
        x = x.reshape(-1, 2).mean(1)
    if rate != sr and len(x):
        t = np.arange(int(len(x) * sr / rate)) * rate / sr
        x = np.interp(t, np.arange(len(x)), x).astype(np.float32)
    return x


def write_wav(path, x, sr):
    import wave
    import numpy as np
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes((np.clip(x, -1, 1) * 32767).astype("<i2").tobytes())


def cache_key(text, mood, version, fmt):
    return hashlib.sha1(f"L1|{fmt}|{version}|{mood}|{text}".encode()).hexdigest()[:16]
