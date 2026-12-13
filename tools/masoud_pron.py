"""Teach Masoud to say a word like you, by voice.

    You:    "مسعود، قول برشا"          (say / pronounce / repeat + the word)
    Masoud: "برشا؟"                   his try that sounds most like you
    You:    "لا، غالط، بارشا"          no, and say it again: he tries the next closest one
    Masoud: "بَرْشا؟"
    You:    "إيه!"                      yes: he keeps that spelling for good (masoud_derja lexicon)

How he finds his tries: the word in different spellings (as written, how Whisper wrote what you
said, a sukun on the first letter as Derja drops the first vowel, final ة said as ا, and the
spellings his AI mind suggests with full vowel marks). Each one is spoken by his Tunisian voice
and compared with the recording of you saying the word: MFCC features (what a sound's spectrum
looks like, frame by frame, normalized so your voice and his can be compared) aligned with DTW
(dynamic time warping, so a slower or faster word still lines up). The smaller the distance, the
closer to you. Every time you say the word again, that recording counts too.

    python tools/masoud_pron.py you.wav برشا      # rank his tries against a recording of you
"""
import concurrent.futures as cf
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import masoud_derja as dj  # noqa: E402

SR = 16000
AR = "ء-ي"
MARKS = re.compile("[ً-ْٰ]")
SAY = re.compile(r"(?:قول|قل|قولي|انطق|أنطق|إنطق|نطق|ننطق|عاود|ردّد|ردد)\s+(?:لي\s+|لكلمة\s+|الكلمة\s+|كلمة\s+|ل)?"
                 r"([%sً-ْ]{2,})" % AR)
YES = re.compile(r"(?<![%s])(إيه|ايه|إي|اي|يه|ييه|باهي|صحيح|صح|هكا|هكاكة|برافو|مزيان|ممتاز|بالضبط|نعم|هيه|هي هي|يس)(?![%s])" % (AR, AR))
NO = re.compile(r"(?<![%s])(لا|لالا|غالط|غلط|خطأ|خاطئ|موش|مش|ماهيش|ما هيش)(?![%s])" % (AR, AR))
TRIES, EXPIRE = 6, 90
SAME = 0.35                     # two tries this close sound the same           # tries per word; a lesson is forgotten after this many quiet seconds


# ---- comparing sounds -------------------------------------------------------------------

def _mel(nfft=512, n=26, sr=SR):
    hz = lambda m: 700 * (10 ** (m / 2595) - 1)
    mel = lambda f: 2595 * np.log10(1 + f / 700)
    pts = np.floor((nfft + 1) * hz(np.linspace(mel(80), mel(sr / 2 - 200), n + 2)) / sr).astype(int)
    fb = np.zeros((n, nfft // 2 + 1))
    for i in range(1, n + 1):
        a, b, c = pts[i - 1], pts[i], pts[i + 1]
        fb[i - 1, a:b] = (np.arange(a, b) - a) / max(1, b - a)
        fb[i - 1, b:c] = (c - np.arange(b, c)) / max(1, c - b)
    return fb


FB = _mel()
DCT = np.cos(np.pi / 26 * (np.arange(26)[None, :] + 0.5) * np.arange(14)[:, None])


def mfcc(x, hop=320):
    """13 MFCCs per 20 ms frame, mean/variance normalized (so two voices can be compared)."""
    x = np.asarray(x, np.float64)
    x = np.append(x[:1], x[1:] - 0.97 * x[:-1])
    if len(x) < 400:
        x = np.pad(x, (0, 400 - len(x)))
    n = 1 + (len(x) - 400) // hop
    frames = x[np.arange(400)[None, :] + hop * np.arange(n)[:, None]] * np.hamming(400)
    power = np.abs(np.fft.rfft(frames, 512)) ** 2 / 512
    c = (np.log(power @ FB.T + 1e-10) @ DCT.T)[:, 1:14]
    return (c - c.mean(0)) / (c.std(0) + 1e-6)


def dtw(a, b):
    """Average frame distance along the best time alignment of a and b."""
    d = np.sqrt(((a[:, None, :] - b[None, :, :]) ** 2).sum(-1))
    n, m = d.shape
    acc = np.full((n + 1, m + 1), np.inf)
    acc[0, 0] = 0
    for i in range(1, n + 1):
        row, prev = acc[i], acc[i - 1]
        for j in range(1, m + 1):
            row[j] = d[i - 1, j - 1] + min(prev[j], prev[j - 1], row[j - 1])
    return acc[n, m] / (n + m)


def trim(x, top_db=35):
    """Cut the silence before and after a sound."""
    if len(x) < 320:
        return x
    e = np.sqrt(np.convolve(x * x, np.ones(320) / 320, "same"))
    keep = np.where(e > e.max() * 10 ** (-top_db / 20))[0]
    return x[max(0, keep[0] - 160): keep[-1] + 160] if len(keep) else x


def voice16(text, voice="ar-TN-HediNeural"):
    """His Tunisian voice saying text, as 16 kHz float samples, silence trimmed."""
    import masoud_say as ms
    with tempfile.TemporaryDirectory() as tmp:
        mp3 = Path(tmp) / "w.mp3"
        ms.tts(text, voice, mp3)
        raw = subprocess.run(["ffmpeg", "-loglevel", "error", "-i", str(mp3), "-ar", str(SR), "-ac", "1", "-f", "f32le", "-"],
                             capture_output=True, check=True).stdout
    return trim(np.frombuffer(raw, np.float32))


# ---- his tries ------------------------------------------------------------------------------

def bare(w):
    return MARKS.sub("", w).strip(" ،,.!؟?«»\"'")


def rule_variants(word):
    """Spellings to try without any AI: as written, a sukun on the first letter (Derja drops
    the first short vowel: نْحِب), short vowels on the first letter, and final ة as ه."""
    b = bare(word)
    out = [word, b]
    if len(b) >= 3:
        out += [b[0] + "ْ" + b[1:], b[0] + "ِ" + b[1:]]
    if b.endswith("ة"):
        out.append(b[:-1] + dj.TA_SAY)
    return out


def ai_variants(word, mind):
    """Spellings his AI mind suggests, with full vowel marks, as Tunisians say the word."""
    if mind is None:
        return []
    prompt = (f"Write the Tunisian Derja word «{bare(word)}» in Arabic letters with full vowel marks (fatha, kasra, damma, "
              "sukun, shadda) exactly as Tunisians pronounce it, so a text-to-speech voice says it right. "
              "Give 4 different plausible versions, one per line, Arabic only, nothing else.")
    for m in [x for x in mind.order() if x in ("claude-api", "groq", "ollama")]:
        try:
            raw = mind._call(m, "You write Tunisian Derja words with vowel marks. Arabic only.",
                             [{"role": "user", "content": prompt}], 200)
        except Exception:
            continue
        return [w for w in (l.strip(" -*•.0123456789)") for l in raw.splitlines()) if re.fullmatch("[%sً-ْ]{2,30}" % AR, w)][:4]
    return []


class Lesson:
    """One word being taught: the recordings of you saying it, his tries and their distances."""

    def __init__(self, word, mind):
        self.word, self.mind = bare(word), mind
        self.recordings, self.tried, self.scores = [], [], {}
        self.cands = []
        for c in rule_variants(word) + ai_variants(word, mind):
            if c not in self.cands:
                self.cands.append(c)
        self.audio = {}
        with cf.ThreadPoolExecutor(4) as ex:        # his voice for every try, in parallel
            for c, a in zip(self.cands, ex.map(self._voice, self.cands)):
                if a is not None and len(a) > 800:
                    self.audio[c] = mfcc(a)
        self.cands = [c for c in self.cands if c in self.audio]
        self.touched = time.time()

    @staticmethod
    def _voice(c):
        try:
            return voice16(c)
        except Exception:
            return None

    def hear(self, pcm, spelled=None):
        """Another recording of you saying the word (and how Whisper spelled it: a try too)."""
        self.recordings.append(mfcc(trim(pcm)))
        if spelled and bare(spelled) not in self.cands:
            a = self._voice(bare(spelled))
            if a is not None and len(a) > 800:
                self.cands.append(bare(spelled))
                self.audio[bare(spelled)] = mfcc(a)
        for c in self.cands:
            self.scores[c] = float(np.mean([dtw(r, self.audio[c]) for r in self.recordings]))
        self.touched = time.time()

    def next_try(self):
        """The closest try he has not said yet, skipping any that sounds like one he already said
        (the voice ignores some vowel marks, so different spellings can sound the same)."""
        if len(self.tried) >= TRIES:
            return None
        for c in sorted((c for c in self.cands if c not in self.tried), key=lambda c: self.scores.get(c, 9e9)):
            if any(dtw(self.audio[c], self.audio[t]) < SAME for t in self.tried):
                continue
            self.tried.append(c)
            return c
        return None


class Teacher:
    """The voice lessons: start one with "قول <word>", answer his try with yes or no."""

    def __init__(self, mind, log=print):
        self.mind, self.log, self.lesson = mind, log, None

    def handle(self, text, pcm, words):
        """-> (mood, what he says) when this utterance is part of a lesson, else None."""
        if self.lesson and time.time() - self.lesson.touched > EXPIRE:
            self.lesson = None
        m = SAY.search(text)
        if m:
            target = bare(m.group(1))
            seg = segment(pcm, words, target)
            self.log(f"  lesson: {target} (his tries are being made)")
            self.lesson = Lesson(target, self.mind)
            self.lesson.hear(seg, None)
            return self._say_next()
        if not self.lesson:
            return None
        if YES.search(text) and not NO.search(text):
            word, best = self.lesson.word, self.lesson.tried[-1]
            self.lesson = None
            if bare(best) != word or best != word:
                dj.teach(word, best)
            self.log(f"  lesson: {word} -> {best} kept")
            return "h", f"باهي! حفظتها: {best}."
        if NO.search(text) or similar_word(words, self.lesson.word):
            hit = similar_word(words, self.lesson.word)
            if hit:                                   # you said the word again: one more recording
                self.lesson.hear(segment(pcm, words, hit["word"]), hit["word"])
            return self._say_next()
        return None

    def _say_next(self):
        t = self.lesson.next_try()
        if t is None:
            word, self.lesson = self.lesson.word, None
            return "s", f"سامحني، ما نجمتش نقول {word} كيفك. علّمهالي بالكتيبة في الصفحة."
        self.log(f"  lesson: try {len(self.lesson.tried)}: {t} (distance {self.lesson.scores.get(t, 0):.3f})")
        return "n", f"{t}؟"


def letters(w):
    return re.sub("[^%s]" % AR, "", MARKS.sub("", w)).replace("ة", "ا").replace("ى", "ي")


def similar_word(words, target):
    """The word in what you said that sounds like the one being taught (Whisper may spell it otherwise)."""
    if not words:
        return None
    t = letters(target)
    best, score = None, 0.0
    for w in words:
        lw = letters(w.get("word", ""))
        if not lw:
            continue
        common = sum(1 for a, b in zip(lw, t) if a == b) + sum(1 for a in set(lw) if a in t)
        s = common / (len(lw) + len(t))
        if s > score:
            best, score = w, s
    return best if score >= 0.45 else None


def segment(pcm, words, target):
    """Your recording of one word, cut by Whisper's word times (the whole utterance if unknown)."""
    if pcm is None:
        return np.zeros(1600, np.float32)
    if words:
        t = letters(target)
        for w in words:
            if letters(w.get("word", "")) == t or bare(w.get("word", "")) == bare(target):
                a, b = int(max(0, w["start"] - 0.06) * SR), int((w["end"] + 0.1) * SR)
                if b - a > 1600:
                    return pcm[a:b]
        hit = similar_word(words, target)
        if hit:
            return pcm[int(max(0, hit["start"] - 0.06) * SR): int((hit["end"] + 0.1) * SR)]
    return pcm


def main():
    import wave
    if len(sys.argv) < 3:
        sys.exit(__doc__)
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except (AttributeError, ValueError):
        pass
    with wave.open(sys.argv[1]) as w:
        x = np.frombuffer(w.readframes(w.getnframes()), np.int16).astype(np.float32) / 32768
    import masoud_mind as mm
    lesson = Lesson(sys.argv[2], mm.Mind())
    lesson.hear(x)
    for c in sorted(lesson.cands, key=lambda c: lesson.scores[c]):
        print(f"{lesson.scores[c]:.3f}  {c}")


if __name__ == "__main__":
    main()
