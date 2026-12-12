"""Timed lyrics for a song, so Masoud's screen show can sing along (karaoke style).

    python tools/masoud_lyrics.py song.mp3                 # -> song.lyrics.json next to the song
    python tools/masoud_lyrics.py song.mp3 --model small   # faster, less exact

Where the words come from, best first:
  1. captions saved next to the song by yt-dlp (song.en.json3 / song.en-*.json3), with word times
  2. faster-whisper on the song itself, with word timestamps: large-v3-turbo when it is
     downloaded (python tools/masoud_lyrics.py --fetch-model), else the small model

Output: [{"t": start s, "e": end s, "text": "...", "words": [[start s, "word"], ...]}, ...]
Needs faster-whisper; if this Python lacks it, the script reruns itself in the JARVIS
venv (Projects/jarvis/.venv), where it is installed. The lyrics stay on this PC,
next to the song (they belong to the song's authors, so they are not part of this repo).
"""
import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path

JARVIS_PY = Path.home() / "Projects" / "jarvis" / ".venv" / "Scripts" / "python.exe"
MODELS = Path(os.environ["MASOUD_MODELS"]) if os.environ.get("MASOUD_MODELS") else (
    Path("D:/masoud/models") if Path("D:/").exists() else None)
MAX_CHARS, GAP = 44, 0.7          # a screen line: up to 44 characters, a new line after a 0.7 s pause


def lines_from_words(words):
    """[(start, end, word)] -> lines broken at pauses, sentence ends and MAX_CHARS."""
    lines, cur = [], []

    def flush():
        if cur:
            lines.append({"t": round(cur[0][0], 2), "e": round(cur[-1][1], 2),
                          "text": " ".join(w for _, _, w in cur),
                          "words": [[round(s, 2), w] for s, _, w in cur]})
            cur.clear()

    for s, e, w in words:
        w = w.strip()
        if not w:
            continue
        if cur and (s - cur[-1][1] > GAP or len(" ".join(x for _, _, x in cur)) + 1 + len(w) > MAX_CHARS):
            flush()
        cur.append((s, e, w))
        if re.search(r"[.!?]$", w) and len(cur) > 2:
            flush()
    flush()
    return lines


def from_json3(path):
    data = json.loads(path.read_text(encoding="utf-8"))
    words = []
    for ev in data.get("events", []):
        t0 = ev.get("tStartMs", 0) / 1000
        segs = ev.get("segs") or []
        for i, sg in enumerate(segs):
            txt = (sg.get("utf8") or "").replace("\n", " ").strip()
            if not txt or txt.startswith("["):
                continue
            s = t0 + sg.get("tOffsetMs", 0) / 1000
            nxt = t0 + segs[i + 1].get("tOffsetMs", 0) / 1000 if i + 1 < len(segs) else s + 0.4
            for j, w in enumerate(txt.split()):
                words.append((s + j * 0.2, max(s + j * 0.2 + 0.1, nxt), w))
    return lines_from_words(words)


def load_model(name):
    """A local copy first (D:\\masoud\\models, then the usual Hugging Face cache); a download
    goes to D:\\masoud\\models, which has the room (C: is nearly full on this PC)."""
    from faster_whisper import WhisperModel
    opts = dict(device="cpu", compute_type="int8", cpu_threads=os.cpu_count() or 4)
    for root in ([str(MODELS)] if MODELS else []) + [None]:
        try:
            return WhisperModel(name, download_root=root, local_files_only=True, **opts)
        except Exception:
            continue
    print(f"downloading the {name} model to {MODELS or 'the Hugging Face cache'}...", flush=True)
    return WhisperModel(name, download_root=str(MODELS) if MODELS else None, **opts)


def have_model(name):
    from faster_whisper.utils import download_model
    for root in ([str(MODELS)] if MODELS else []) + [None]:
        try:
            download_model(name, local_files_only=True, cache_dir=root)
            return True
        except Exception:
            continue
    return False


def from_whisper(song, model_name, prompt):
    model = load_model(model_name)
    segments, info = model.transcribe(str(song), language="en", word_timestamps=True, vad_filter=False,
                                      condition_on_previous_text=False, beam_size=5,
                                      initial_prompt=prompt or None)
    words = []
    for seg in segments:
        if seg.no_speech_prob > 0.8 and seg.avg_logprob < -1:
            continue
        for w in seg.words or []:
            words.append((w.start, w.end, w.word))
    return lines_from_words(words)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("song", nargs="?")
    ap.add_argument("--fetch-model", action="store_true", help="download large-v3-turbo (1.6 GB) to D:\\masoud\\models")
    ap.add_argument("--model", default="auto",
                    help="auto: large-v3-turbo when it is on this PC, else small; or any faster-whisper model name")
    ap.add_argument("--prompt", default="", help="hint for the transcriber, e.g. the song's name and artist")
    ap.add_argument("--out")
    args = ap.parse_args()
    if args.fetch_model or not args.song:
        if not args.fetch_model:
            ap.error("give a song file (or --fetch-model)")
        try:
            from faster_whisper.utils import download_model
        except ImportError:
            if JARVIS_PY.exists() and Path(sys.executable).resolve() != JARVIS_PY.resolve():
                sys.exit(subprocess.call([str(JARVIS_PY), __file__] + sys.argv[1:]))
            sys.exit("faster-whisper is missing: pip install faster-whisper")
        print(download_model("large-v3-turbo", cache_dir=str(MODELS) if MODELS else None))
        return
    song = Path(args.song)
    out = Path(args.out) if args.out else song.with_suffix(".lyrics.json")
    caps = sorted(song.parent.glob(song.stem + ".en*.json3"))
    if caps:
        lines, how = from_json3(caps[0]), f"captions {caps[0].name}"
    else:
        try:
            import faster_whisper  # noqa: F401
        except ImportError:
            if JARVIS_PY.exists() and Path(sys.executable).resolve() != JARVIS_PY.resolve():
                sys.exit(subprocess.call([str(JARVIS_PY), __file__] + sys.argv[1:]))
            sys.exit("faster-whisper is missing: pip install faster-whisper")
        name = args.model
        if name == "auto":
            name = "large-v3-turbo" if have_model("large-v3-turbo") else "small"
        lines, how = from_whisper(song, name, args.prompt), f"whisper {name}"
    out.write_text(json.dumps(lines, ensure_ascii=False, indent=1), encoding="utf-8")
    words = sum(len(l["words"]) for l in lines)
    span = f"{lines[0]['t']:.1f}-{lines[-1]['e']:.1f} s" if lines else "-"
    print(f"{out.name}: {len(lines)} lines, {words} words, {span} ({how})")


if __name__ == "__main__":
    main()
