"""Masoud's ear: talk to him in Derja on the PC's microphone, he answers out loud on the robot.

Runs inside masoud_live.py (a thread). Modes (masoud_live.py --ear, or "ear" in mind.json):
  name    (default) call him by name, "مسعود" / "Masoud", then just talk: he keeps listening
          for 45 s after each exchange, so a conversation flows without repeating his name
  always  everything said near the PC is for him
  off     no listening

How it hears:
  * the microphone: the Windows default input when it picks up sound, else the first input
    that does (a muted laptop mic reads pure silence; Bluetooth earbuds work). --mic NAME picks one.
  * a voice-activity gate on the sound level, against a noise floor it keeps learning; an
    utterance ends after 0.7 s of quiet (15 s at most). It does not listen while he is talking,
    so he never answers himself.
  * Whisper writes it down: Groq's whisper-large-v3-turbo with your Groq key (well under a
    second), else large-v3-turbo on this PC through the JARVIS venv (slower). The transcriber
    gets a hint in Derja, with the words he has learned from you, so it spells Derja, not MSA.
  * phrases Whisper invents on silence ("thanks for watching", subtitle credits) are dropped.

What you say in Arabic letters is kept on this PC (heard.jsonl in his home folder, see masoud_home.py): his
mind sees how you talk and picks up your words (masoud_derja.py, the "learned" part).

    python tools/masoud_ear.py --mics                 # the inputs and how much each one hears
    python tools/masoud_ear.py --test                 # say something: see what he would hear
"""
import argparse
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
import uuid
import wave
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import masoud_derja as dj  # noqa: E402

SR, BLOCK = 16000, 480                     # 30 ms blocks
SILENT = 2.5e-5                            # a muted mic reads ~1e-5; a live one in a quiet room 5e-5 and up
JARVIS_PY = Path.home() / "Projects" / "jarvis" / ".venv" / "Scripts" / "python.exe"
MODELS = Path("D:/masoud/models") if Path("D:/").exists() else None
NAME = re.compile(r"مسعود|مسعوود|مصعود|سعود|masoud|massoud|messaoud|mas3oud|masood", re.I)
WINDOW = 45                                # seconds he keeps listening after an exchange
LOCAL_TIMEOUT = 120                        # seconds this PC gets to write one sentence down
LOCAL_REST = 900                           # after a timeout this PC is too busy: not tried again for 15 min
# What Whisper writes when it hears silence or music (seen in Arabic and Latin).
JUNK = re.compile(r"ترجمة|اشتركوا|اشترك في|شكرا للمشاهدة|شكراً للمشاهدة|شكرا على المشاهدة|نانسي قنقر|"
                  r"موسيقى|thank you for watching|thanks for watching|sous-titr|amara\.org|subscribe", re.I)


def log(*a):
    print(*a, flush=True)


def looped(text):
    """Whisper on noise often repeats one made-up word ("رسكت، رسكت، رسكت،"). A person repeats
    short words ("لا لا لا"), so only a longer word said 3+ times, or a long text of a few words
    going round, counts as a loop."""
    w = [x for x in re.findall(r"\w+", text) if x not in REPEATABLE]
    if len(w) >= 3 and len(set(w)) == 1 and len(w[0]) >= 3:
        return True
    return len(w) >= 6 and len(set(w)) * 3 <= len(w)


# words people really do say again and again ("باهي باهي باهي" during a lesson)
REPEATABLE = {"باهي", "إيه", "ايه", "إي", "اي", "نعم", "يزي", "هيا", "أيا", "ايا", "برا", "شكرا", "صحيح",
              "مسعود", "سعود", "لا", "ok", "okay", "yes", "no", "oui", "non"}


# ---- the microphone -----------------------------------------------------------------

def inputs():
    import sounddevice as sd
    out = []
    for i, d in enumerate(sd.query_devices()):
        if d["max_input_channels"] < 1 or sd.query_hostapis(d["hostapi"])["name"] != "MME":
            continue
        if re.search(r"mappeur|mapper|cable|vb-audio|stereo mix|mixage", d["name"], re.I):
            continue
        out.append((i, d["name"]))
    return out


def level(device, seconds=0.6):
    import sounddevice as sd
    try:
        x = sd.rec(int(seconds * SR), samplerate=SR, channels=1, dtype="float32", device=device)
        sd.wait()
        return float(np.sqrt(np.mean(x[:, 0] ** 2)))
    except Exception:
        return -1.0


def pick_mic(prefer=None):
    """-> (device index, name, level). The preferred one, else the default when it hears
    anything, else the input that hears the most."""
    import sounddevice as sd
    mics = inputs()
    if prefer:
        for i, n in mics:
            if prefer.lower() in n.lower():
                return i, n, level(i)
    default = sd.default.device[0]
    dname = sd.query_devices(default)["name"] if default is not None and default >= 0 else ""
    order = sorted(mics, key=lambda m: 0 if dname and (m[1] in dname or dname in m[1]) else 1)
    best = None
    for i, n in order:
        lv = level(i)
        if lv > 2e-4:                              # clearly alive: take it
            return i, n, lv
        if best is None or lv > best[2]:
            best = (i, n, lv)
    return best or (None, "no microphone", 0.0)


# ---- writing it down ------------------------------------------------------------------

def wav_bytes(pcm):
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes((np.clip(pcm, -1, 1) * 32767).astype("<i2").tobytes())
    return buf.getvalue()


class RateLimited(Exception):
    """Groq's free transcriptions are used up (2026-12-14: 100 a day per model, rolling)."""
    def __init__(self, wait):
        super().__init__(f"Groq's free transcriptions are used up for now (back in about {max(1, wait // 60)} min)")
        self.wait = wait


def groq_transcribe(wav, key, prompt, language):
    """-> (text, [{"word", "start", "end"}]) from Groq's Whisper. Each model has its own daily
    limit, so a used-up one hands over to the other; both used up -> RateLimited(seconds to wait)."""
    boundary = uuid.uuid4().hex
    waits = []
    for model in ("whisper-large-v3-turbo", "whisper-large-v3"):
        fields = [("model", model), ("response_format", "verbose_json"), ("temperature", "0"), ("prompt", prompt),
                  ("timestamp_granularities[]", "word"), ("timestamp_granularities[]", "segment")]
        if language:
            fields.append(("language", language))
        body = b"".join(f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode()
                        for k, v in fields)
        body += (f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="you.wav"\r\n'
                 f"Content-Type: audio/wav\r\n\r\n").encode() + wav + f"\r\n--{boundary}--\r\n".encode()
        req = urllib.request.Request("https://api.groq.com/openai/v1/audio/transcriptions", body,
                                     {"Authorization": f"Bearer {key}", "User-Agent": "masoud/1.0",
                                      "Content-Type": f"multipart/form-data; boundary={boundary}"})
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                got = json.loads(r.read().decode())
                return got.get("text", ""), got.get("words") or []
        except urllib.error.HTTPError as e:
            if e.code in (400, 404) and model != "whisper-large-v3":
                continue                         # that model is gone: the other one
            if e.code == 429:
                try:
                    waits.append(int(float(e.headers.get("retry-after") or 60)))
                except ValueError:
                    waits.append(60)
                continue                         # this model's limit is used up: the other one
            raise
    if waits:
        raise RateLimited(min(waits))
    return "", []


def local_transcribe(wav, prompt, language):
    """large-v3-turbo on this PC, in the JARVIS venv (faster-whisper lives there)."""
    with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as f:
        f.write(wav)
        path = f.name
    try:
        py = JARVIS_PY if JARVIS_PY.exists() else Path(sys.executable)
        r = subprocess.run([str(py), __file__, "--transcribe", path, "--prompt", prompt, "--language", language or ""],
                           capture_output=True, text=True, encoding="utf-8", timeout=LOCAL_TIMEOUT,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return r.stdout.strip().splitlines()[-1] if r.stdout.strip() else ""
    finally:
        os.unlink(path)


def _transcribe_here(path, prompt, language):
    from faster_whisper import WhisperModel
    model = None
    for name, root in (("large-v3-turbo", str(MODELS) if MODELS else None), ("large-v3-turbo", None), ("small", None)):
        try:
            model = WhisperModel(name, device="cpu", compute_type="int8", download_root=root, local_files_only=True)
            break
        except Exception:
            continue
    segs, _ = model.transcribe(path, language=language or None, initial_prompt=prompt or None, beam_size=5,
                               vad_filter=True, condition_on_previous_text=False)
    print(" ".join(s.text.strip() for s in segs))


# ---- the ear ------------------------------------------------------------------------------

class Ear:
    def __init__(self, on_heard, busy, groq_key, language="ar", mode="name", mic=None):
        """on_heard(text) gets every utterance meant for him; busy() is True while he talks."""
        self.on_heard, self.busy, self.key = on_heard, busy, groq_key
        self.language, self.mode, self.prefer = language, mode, mic
        self.last_exchange = 0.0
        self.groq_wait_until = 0.0     # Groq's free transcriptions used up: not asked again before this
        self.local_off_until = 0.0     # this PC was too slow to write one down: not asked again before this
        self.device, self.mic_name, self.hearing, self.writing = None, "", False, False
        self.jobs = []
        self.cv = threading.Condition()

    def start(self):
        if self.mode == "off":
            return
        threading.Thread(target=self.listen, daemon=True).start()
        threading.Thread(target=self.writer, daemon=True).start()

    def busy_hearing(self):
        """You are talking, or he is still writing down what you said."""
        return self.hearing or self.writing or bool(self.jobs)

    def listening_now(self):
        return self.mode == "always" or time.time() - self.last_exchange < WINDOW

    def exchanged(self):
        """He answered: keep listening without his name for a while."""
        self.last_exchange = time.time()

    def listen(self):
        import sounddevice as sd
        told = False                               # say it once, not every 30 s all night
        while True:
            self.device, self.mic_name, lv = pick_mic(self.prefer)
            if self.device is None or lv <= SILENT:
                if not told:
                    log(f"ear: every microphone is silent (muted?); checking every 30 s ({self.mic_name}, level {lv:.5f})")
                    told = True
                time.sleep(30)
                continue
            told = False
            log(f"ear: listening on {self.mic_name} (level {lv:.4f}); mode {self.mode}"
                + (": call him مسعود to start" if self.mode == "name" else ""))
            try:
                self._run(sd)
            except Exception as e:                 # earbuds gone, device changed...
                log(f"ear: the microphone stopped ({type(e).__name__}); looking again")
                time.sleep(3)

    def _run(self, sd):
        floor, speech, quiet, pre = None, [], 0, []
        guard_until = 0.0
        with sd.InputStream(samplerate=SR, channels=1, dtype="float32", blocksize=BLOCK, device=self.device) as st:
            while True:
                block, _ = st.read(BLOCK)
                block = block[:, 0].copy()
                rms = float(np.sqrt(np.mean(block * block)))
                if self.busy():                    # he is talking: don't hear him, and not his echo
                    guard_until = time.time() + 0.5
                    speech, quiet, self.hearing = [], 0, False
                    continue
                if time.time() < guard_until:
                    continue
                floor = rms if floor is None else floor
                thr = max(floor * 3.5, floor + 0.003)
                if not speech:
                    floor += (rms - floor) * (0.05 if rms < thr else 0.002)   # learn the room's noise
                    pre = (pre + [block])[-10:]                              # 300 ms before the voice
                    if rms > thr:
                        speech, quiet, self.hearing = pre + [block], 0, True
                    continue
                speech.append(block)
                quiet = quiet + 1 if rms < thr * 0.8 else 0
                if quiet >= 23 or len(speech) >= 500:                       # 0.7 s of quiet, or 15 s
                    voiced = len(speech) - quiet
                    pcm, speech, quiet, self.hearing = np.concatenate(speech), [], 0, False
                    if voiced >= 12:                                         # at least ~0.35 s of voice
                        with self.cv:
                            self.jobs.append(pcm)
                            self.cv.notify()

    def writer(self):
        while True:
            with self.cv:
                while not self.jobs:
                    self.cv.wait()
                pcm = self.jobs.pop(0)
                self.writing = True
            try:
                peak = float(np.max(np.abs(pcm))) or 1.0
                pcm = pcm * min(8.0, 0.7 / peak)           # quiet mics (earbuds) come up to a good level
                text, words = self.write_down(pcm)
            finally:
                self.writing = False
            if not text:
                continue
            if self.mode == "name" and not self.listening_now() and not NAME.search(text):
                log(f"ear: heard, not for him (no name): {text}")
                continue
            log(f"ear: hears: {text}")
            self.last_exchange = time.time()
            try:
                self.on_heard(text, pcm, words)
            except Exception as e:
                log(f"ear: could not answer: {e}")

    def write_down(self, pcm):
        """-> (text, word times or None); ("", None) for nothing worth answering."""
        wav = wav_bytes(pcm)
        prompt = dj.asr_prompt()
        text, words = None, None
        if self.key and time.time() >= self.groq_wait_until:
            try:
                text, words = groq_transcribe(wav, self.key, prompt, self.language)
            except RateLimited as e:                 # said once; no asking again until it frees up
                self.groq_wait_until = time.time() + max(30, e.wait)
                log(f"ear: {e}; until then only this PC can write down what you say")
            except Exception as e:
                log(f"ear: Groq could not write it down ({e}); trying this PC")
        if text is None:
            if time.time() < self.local_off_until:
                return "", None                      # nothing can write it down just now (said above)
            try:
                text = local_transcribe(wav, prompt, self.language)
            except subprocess.TimeoutExpired:        # a busy PC: each try would burn LOCAL_TIMEOUT s of CPU
                self.local_off_until = time.time() + LOCAL_REST
                log(f"ear: this PC is too busy to write it down (over {LOCAL_TIMEOUT} s); "
                    f"not trying it again for {LOCAL_REST // 60} min")
                return "", None
            except Exception as e2:
                log(f"ear: could not write it down: {e2}")
                return "", None
        text = dj.clean_heard(re.sub(r"\s+", " ", text or "").strip())   # برشاؤ -> برشا: never learned or said back
        if len(re.sub(r"\W", "", text)) < 2 or JUNK.search(text) or text == prompt.strip():
            return "", None
        if looped(text):
            log(f"ear: a Whisper loop on noise, dropped: {text}")
            return "", None
        if self.language == "ar" and not re.search("[\u0600-\u06FF]", text):
            log(f"ear: not Arabic, dropped: {text}")      # Whisper sometimes writes noise as Icelandic
            return "", None
        return text, words


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--mics", action="store_true", help="list the inputs and how much each one hears")
    ap.add_argument("--test", action="store_true", help="listen and print what he would hear (Ctrl+C to stop)")
    ap.add_argument("--mic", help="part of a microphone's name")
    ap.add_argument("--transcribe", help=argparse.SUPPRESS)
    ap.add_argument("--prompt", default="", help=argparse.SUPPRESS)
    ap.add_argument("--language", default="ar", help=argparse.SUPPRESS)
    args = ap.parse_args()
    for f in (sys.stdout, sys.stderr):
        try:
            f.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass
    if args.transcribe:
        return _transcribe_here(args.transcribe, args.prompt, args.language)
    if args.mics:
        for i, n in inputs():
            print(f"{i:3d}  {n:50s} level {level(i):.5f}")
        return
    if args.test:
        import masoud_mind as mm
        mind = mm.Mind()
        ear = Ear(lambda t, pcm, words: print("for him:", t, [w.get("word") for w in words or []]), lambda: False, mind.key("groq_key", "GROQ_API_KEY"), mode="always", mic=args.mic)
        ear.start()
        try:
            while True:
                time.sleep(1)
        except KeyboardInterrupt:
            return
    ap.print_help()


if __name__ == "__main__":
    main()
