"""How clearly does Masoud say his Derja? An automatic pronunciation check.

    python tools/masoud_voicecheck.py                      # the default test lines, every candidate voice
    python tools/masoud_voicecheck.py --text "شنوّة أحوالك اليوم؟"   # one line
    python tools/masoud_voicecheck.py --lines his          # his own Derja lines (masoud_live.py)

Each line is spoken by each candidate voice, put through exactly what his speaker gets
(masoud_say.to_u8: pitch, 300-3400 Hz, squashed loud, 8 kHz 8-bit), then written back by
Whisper large-v3-turbo. The fewer letters Whisper gets wrong, the clearer the line came out.
Lines and words that come back wrong are the ones to teach him (masoud_derja.py --teach,
or "Teach him a word" on the chat page) and to check by ear.

Whisper writes what it hears in Arabic spelling, often closer to MSA than Derja, so the score
is a comparison between voices and spellings, not a grade: a native ear has the last word.
Rendering needs edge-tts >= 7.3.1 (this Python); scoring runs in the JARVIS venv
(faster-whisper), with the model in D:\\masoud\\models. Work files: D:\\masoud\\tmp\\voicecheck.
"""
import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
import unicodedata
import wave
from pathlib import Path

HERE = Path(__file__).resolve().parent
JARVIS_PY = Path.home() / "Projects" / "jarvis" / ".venv" / "Scripts" / "python.exe"
WORK = Path("D:/masoud/tmp/voicecheck") if Path("D:/").exists() else Path(tempfile.gettempdir()) / "masoud-voicecheck"
MODELS = Path("D:/masoud/models") if Path("D:/").exists() else None
CANDIDATES = [("hedi", "ar-TN-HediNeural", 1.12), ("hedi-natural", "ar-TN-HediNeural", 1.0),
              ("reem", "ar-TN-ReemNeural", 1.12), ("remy", "fr-FR-RemyMultilingualNeural", 1.12)]
TESTS = ["عسلامة! أنا مسعود، صاحبك على البيرو.", "شنوّة أحوالك اليوم؟ حكيلي حاجة تفرّح.",
         "توّا قاعد نستنّى فيك، وإنتِ شنوّة تعمل؟", "ما نعرفش، أما نحب نعاونك.", "يا حسرة عليك! ارتاح شوية.",
         "دوخة! بالشوية عليا!", "باهي برشا، نكملو الخدمة غدوة.", "شبيك ساكت؟ فمّا حاجة؟",
         "أربعة وثمانين! شبيك، تحب تمتحنّي؟", "الوقت فات... برّا ارقد، تصبح على خير."]


def norm(t):
    """Arabic letters only, spelling variants folded (alef forms, ta marbuta, final ya), no marks."""
    t = unicodedata.normalize("NFKC", t)
    t = re.sub("[\u064B-\u065F\u0670\u0640]", "", t)                 # vowel marks, shadda, tatweel
    t = re.sub("[إأآٱ]", "ا", t).replace("ة", "ه").replace("ى", "ي").replace("ؤ", "و").replace("ئ", "ي")
    return re.sub("[^\u0621-\u064A ]", "", t).split()


def cer(ref, hyp):
    a, b = " ".join(norm(ref)), " ".join(norm(hyp))
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1] / max(1, len(a))


def missed_words(ref, hyp):
    got = set(norm(hyp))
    return [w for w in norm(ref) if w not in got]


def render(lines, out):
    sys.path.insert(0, str(HERE))
    import masoud_derja as dj
    import masoud_say as ms
    out.mkdir(parents=True, exist_ok=True)
    jobs = []
    for i, line in enumerate(lines):
        for name, voice, pitch in CANDIDATES:
            wav = out / f"{i:02d}-{name}.wav"
            if not wav.exists():
                try:
                    with tempfile.TemporaryDirectory() as tmp:
                        mp3 = Path(tmp) / "say.mp3"
                        ms.tts(dj.spoken(line), voice, mp3)
                        data = ms.to_u8(mp3, pitch)
                except Exception as e:                  # e.g. Remy no longer reads Arabic: no audio at all
                    print(f"  {name}: no audio for line {i + 1} ({type(e).__name__})", flush=True)
                    continue
                with wave.open(str(wav), "wb") as w:
                    w.setnchannels(1)
                    w.setsampwidth(1)
                    w.setframerate(ms.RATE)
                    w.writeframes(data)
            jobs.append({"i": i, "voice": name, "ref": line, "wav": str(wav)})
    (out / "jobs.json").write_text(json.dumps(jobs, ensure_ascii=False), encoding="utf-8")
    return out / "jobs.json"


def score(jobs_path):
    from faster_whisper import WhisperModel
    jobs = json.loads(Path(jobs_path).read_text(encoding="utf-8"))
    model = None
    for root in ([str(MODELS)] if MODELS else []) + [None]:
        try:
            model = WhisperModel("large-v3-turbo", device="cpu", compute_type="int8", download_root=root, local_files_only=True)
            break
        except Exception:
            continue
    if model is None:
        sys.exit("large-v3-turbo is not on this PC: python tools/masoud_lyrics.py --fetch-model")
    for j in jobs:
        segs, _ = model.transcribe(j["wav"], language="ar", beam_size=5, vad_filter=False, condition_on_previous_text=False)
        j["heard"] = " ".join(s.text.strip() for s in segs)
        j["cer"] = round(cer(j["ref"], j["heard"]), 3)
        j["missed"] = missed_words(j["ref"], j["heard"])
    Path(jobs_path).write_text(json.dumps(jobs, ensure_ascii=False, indent=1), encoding="utf-8")


def report(jobs_path):
    jobs = json.loads(Path(jobs_path).read_text(encoding="utf-8"))
    names = [c[0] for c in CANDIDATES]
    print("letters Whisper got wrong (lower = clearer), per voice:")
    lines = len({j["i"] for j in jobs})
    names = [n for n in names if sum(j["voice"] == n for j in jobs) == lines] + [n for n in names if 0 < sum(j["voice"] == n for j in jobs) < lines]
    for c in CANDIDATES:
        if not any(j["voice"] == c[0] for j in jobs):
            print(f"  {c[0]:13s} no audio at all ({c[1]} would not speak these lines)")
    for n in names:
        mine = [j["cer"] for j in jobs if j["voice"] == n]
        print(f"  {n:13s} {100 * sum(mine) / len(mine):5.1f}%   " + " ".join(f"{100 * c:3.0f}" for c in mine))
    best = min(names, key=lambda n: sum(j["cer"] for j in jobs if j["voice"] == n) / max(1, sum(j["voice"] == n for j in jobs)))
    print(f"clearest: {best}")
    print(f"words {best} did not get across (teach these, or check them by ear):")
    for j in jobs:
        if j["voice"] == best and j["missed"]:
            print(f"  line {j['i'] + 1}: {' '.join(j['missed'])}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--text", action="append", help="a line to check (repeatable)")
    ap.add_argument("--lines", choices=("tests", "his"), default="tests")
    ap.add_argument("--score", help=argparse.SUPPRESS)       # internal: the JARVIS venv scores a jobs file
    args = ap.parse_args()
    for f in (sys.stdout, sys.stderr):
        try:
            f.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass
    if args.score:
        return score(args.score)
    if args.text:
        lines = args.text
    elif args.lines == "his":
        sys.path.insert(0, str(HERE))
        import masoud_live as ml
        lines = [ml.GREETING["tn"], ml.OFFLINE["tn"]] + [v["tn"] for v in ml.LINES.values()] + ml.CHATTER["tn"] + [c[2] for c in ml.CLOCK["tn"]]
    else:
        lines = TESTS
    jobs = render(lines, WORK / ("his" if args.lines == "his" and not args.text else "tests" if not args.text else "custom"))
    print(f"rendered {len(lines)} lines x {len(CANDIDATES)} voices; transcribing...", flush=True)
    py = JARVIS_PY if JARVIS_PY.exists() else Path(sys.executable)
    subprocess.run([str(py), __file__, "--score", str(jobs)], check=True)
    report(jobs)


if __name__ == "__main__":
    main()
