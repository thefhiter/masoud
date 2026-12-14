"""Teach Masoud by talking (the Teach page, http://127.0.0.1:8766/teach).

You press the button and talk; Whisper writes it down; you fix any word it got wrong and keep it.
What he does with it:
  - Your phrases: an everyday situation ("Say thank you") -> how YOU say it. When his mind means
    the same thing, it says it your way (masoud_derja.learned_block puts them in his Derja guide).
  - How you talk: every few recordings his AI mind studies all of them and writes a few short
    rules (your go-to words, how you greet, thank, refuse, joke, the French you mix in). The
    rules go into his Derja guide too, so every answer copies your way of talking.
  - Your words: the Derja words in what you said, with their meanings (masoud_derja.learn).
  - How a word sounds: "Match my voice" says a word in different spellings with his voice and
    ranks them against your recording (masoud_pron: MFCC + DTW); the one you keep goes into his
    lexicon, so he says it like you from then on.
Everything stays on this PC, in his home folder: teach.jsonl, style.json and teach/<id>.wav.
"""
import base64
import json
import re
import subprocess
import threading
import time
import wave

import numpy as np

import masoud_home as mh
import masoud_derja as dj
import masoud_ear as me

SR = 16000
CLIPS = mh.HOME / "teach"
ID = re.compile(r"^\d{8}-\d{6}(-\d{1,3})?$")
MAX_SECONDS = 30
STUDY_EVERY = 3            # new phrases before he studies how you talk again

# Everyday things to say, so he learns your way of saying what he says most.
CONCEPTS = [
    "Say hi to a friend you haven't seen in a while", "Ask how someone is doing", "Say you're fine, thank God",
    "Say thank you", "Say you're welcome", "Say sorry", "Say you're really tired", "Say you're hungry",
    "Say it's so hot today", "Say it's freezing", "Say that's too expensive", "Say \"that's great!\"",
    "Say \"no way!\"", "Tell someone to wait a little", "Say you didn't understand", "Ask someone to say it again",
    "Say \"don't worry\"", "Say \"of course\"", "Say \"let's go\"", "Ask what someone is doing",
    "Ask where someone is", "Say you're busy right now", "Say you're bored", "Say you're happy for them",
    "Tease a friend, kindly", "Say \"I'm kidding\"", "Tell someone to stop talking", "Say good night",
    "Say see you tomorrow", "Celebrate good news", "Comfort someone who is sad", "Say you love it",
    "Say you don't like it", "Say \"enough!\"", "Say \"leave it, never mind\"", "Ask \"what's wrong?\"",
]

_studying = threading.Event()


# ---- recordings ---------------------------------------------------------------------------

def decode(b64):
    """The page's recording (webm/opus, base64) -> 16 kHz float samples."""
    raw = base64.b64decode(b64.split(",", 1)[-1])
    out = subprocess.run(["ffmpeg", "-loglevel", "error", "-i", "pipe:0", "-ar", str(SR), "-ac", "1", "-f", "f32le", "-"],
                         input=raw, capture_output=True, check=True,
                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
    return np.frombuffer(out, np.float32)[: SR * MAX_SECONDS].copy()


def new_id():
    base = time.strftime("%Y%m%d-%H%M%S")
    i, rid = 0, base
    while (CLIPS / f"{rid}.wav").exists():
        i += 1
        rid = f"{base}-{i}"
    return rid


def save_clip(rid, pcm):
    CLIPS.mkdir(parents=True, exist_ok=True)
    (CLIPS / f"{rid}.wav").write_bytes(me.wav_bytes(pcm))


def load_clip(rid):
    if not ID.match(rid or ""):
        return None
    try:
        with wave.open(str(CLIPS / f"{rid}.wav"), "rb") as w:
            return np.frombuffer(w.readframes(w.getnframes()), "<i2").astype(np.float32) / 32768
    except (OSError, wave.Error):
        return None


def clip_bytes(rid):
    if not ID.match(rid or ""):
        return None
    try:
        return (CLIPS / f"{rid}.wav").read_bytes()
    except OSError:
        return None


def hear(b64, groq_key):
    """A recording from the page -> {"id", "text", "words"}; the clip and Whisper's word times are kept."""
    pcm = decode(b64)
    if len(pcm) < SR // 3:
        raise ValueError("too short")
    peak = float(np.max(np.abs(pcm)))
    if peak < 0.003:
        raise ValueError("silent")
    pcm = pcm * min(8.0, 0.7 / peak)                 # quiet earbuds mic: up to +18 dB, for Whisper and for you
    rid = new_id()
    save_clip(rid, pcm)
    wav, prompt, words = me.wav_bytes(pcm), dj.asr_prompt(), []
    if groq_key:
        try:
            text, words = me.groq_transcribe(wav, groq_key, prompt, "ar")
        except Exception:
            text = me.local_transcribe(wav, prompt, "ar")
    else:
        text = me.local_transcribe(wav, prompt, "ar")
    text = re.sub(r"\s+", " ", text or "").strip()
    if me.JUNK.search(text) or me.looped(text):
        text = ""
    words = [{"word": w.get("word", ""), "start": w.get("start", 0), "end": w.get("end", 0)} for w in words or []]
    (CLIPS / f"{rid}.json").write_text(json.dumps({"heard": text, "words": words}, ensure_ascii=False), encoding="utf-8")
    return {"id": rid, "text": text, "words": [w["word"] for w in words]}


def words_of(rid):
    try:
        return json.loads((CLIPS / f"{rid}.json").read_text(encoding="utf-8")).get("words", [])
    except (OSError, ValueError):
        return []


# ---- what you taught him -------------------------------------------------------------------

def entries():
    """Your phrases, newest first (a later line with the same id wins; deleted ones are gone)."""
    seen = {}
    try:
        rows = dj.TEACH_LOG.read_text(encoding="utf-8").splitlines()
    except OSError:
        rows = []
    for row in rows:
        try:
            e = json.loads(row)
        except ValueError:
            continue
        if isinstance(e, dict) and e.get("id"):
            seen[e["id"]] = e
    return sorted((e for e in seen.values() if not e.get("deleted")), key=lambda e: e.get("t", 0), reverse=True)


def _append(e):
    mh.HOME.mkdir(parents=True, exist_ok=True)
    with open(dj.TEACH_LOG, "a", encoding="utf-8") as f:
        f.write(json.dumps(e, ensure_ascii=False) + "\n")


def save(rid, text, concept=""):
    text = re.sub(r"\s+", " ", str(text or "")).strip()[:200]
    concept = str(concept or "").strip()[:120]
    if not ID.match(rid or "") or not (CLIPS / f"{rid}.wav").exists():
        raise ValueError("no recording")
    if text and not re.search("[؀-ۿ]", text):
        raise ValueError("write the words in Arabic letters, or leave them empty")
    # The words are optional: the recording itself teaches him (masoud_learned_voice); the words
    # only let his mind use the phrase too.
    if concept:                                      # a situation said again: the new way replaces the old one
        for old in entries():
            if old.get("concept") == concept and old["id"] != rid:
                delete(old["id"])
    e = {"id": rid, "t": round(time.time()), "text": text, "concept": concept}
    _append(e)
    if text:
        dj.remember_heard(text)                      # one of the sentences his mind copies
    return e


def delete(rid):
    if not ID.match(rid or ""):
        raise ValueError("bad id")
    for e in entries():
        if e["id"] == rid and e.get("text"):
            dj.forget_heard(e["text"])           # and no longer one of the sentences his mind copies
    _append({"id": rid, "t": round(time.time()), "deleted": True})
    for ext in (".wav", ".json", ".masoud.wav"):        # .masoud.wav: your recording in his voice
        try:
            (CLIPS / f"{rid}{ext}").unlink()
        except OSError:
            pass


def discard(rid):
    """A recording you didn't keep."""
    if ID.match(rid or "") and rid not in {e["id"] for e in entries()}:
        delete(rid)


# ---- how you talk: his mind studies your phrases ---------------------------------------------

STUDY = """Here is how one Tunisian person talks, in their own Derja, recorded by voice. Some lines say what they meant.
{lines}
{old}Write at most {n} short rules, in English, for a robot that must talk exactly like this person: their go-to words and
expressions (quote their Derja in Arabic letters, exactly as they said it), how they greet, thank, react, joke or ask,
any French words they mix in, how short their sentences are. Every rule must come from something in these lines:
never guess how they would say anything they did not say. Fewer rules are better than invented ones.
No personal facts about them. One rule per line, starting with "- "."""


def studying():
    return _studying.is_set()


def due():
    st = dj.style()
    return len(entries()) - st.get("count", 0) >= STUDY_EVERY


def study(mind, log=print):
    """His AI mind reads your last 40 phrases and writes the rules of how you talk (style.json)."""
    if _studying.is_set():
        return False
    _studying.set()
    try:
        es = [e for e in entries() if e.get("text")][:40]      # recordings kept without words teach his voice only
        if not es:
            return False
        lines = "\n".join(f"- ({e['concept']}) {e['text']}" if e.get("concept") else f"- {e['text']}" for e in reversed(es))
        notes = dj.style_notes()
        old = ("Rules you wrote before (keep what still holds, fix what these lines contradict):\n"
               + "\n".join("- " + n for n in notes) + "\n") if notes else ""
        prompt = STUDY.format(lines=lines, old=old, n=min(8, 1 + len(es)))
        import masoud_mind as mm
        for m in [x for x in mind.order() if x in mm.API_MINDS]:
            try:
                raw = mind._call(m, "You describe how a person talks, as short rules. Plain lines only.",
                                 [{"role": "user", "content": prompt}], 700)
            except Exception:
                continue
            rules = [re.sub(r"^[\s\-*•\d.)]+", "", l).strip() for l in raw.splitlines() if re.match(r"^\s*[-*•]", l)]
            rules = [r[:220] for r in rules if len(r) > 8][:min(8, 1 + len(es))]
            if rules:
                dj.save_style(rules, len(entries()))
                log("  studied how you talk: " + str(len(rules)) + " rules")
                return True
        return False
    finally:
        _studying.clear()


def study_later(mind, log=print):
    threading.Thread(target=study, args=(mind, log), daemon=True).start()


# ---- how a word sounds: match your voice -------------------------------------------------------

def match(rid, word, mind):
    """His tries at word, closest to your recording first: [{"say", "distance"}]."""
    import masoud_pron as mp
    pcm = load_clip(rid)
    word = mp.bare(word or "")
    if pcm is None or not re.fullmatch("[ء-يً-ْ]{2,30}", word):
        raise ValueError("no recording or not an Arabic word")
    seg = mp.segment(pcm, words_of(rid), word)
    lesson = mp.Lesson(word, mind)
    if word in dj.lexicon() and dj.lexicon()[word] not in lesson.cands:     # what he says now is a try too
        a = lesson._voice(dj.lexicon()[word])
        if a is not None and len(a) > 800:
            lesson.cands.append(dj.lexicon()[word])
            lesson.audio[dj.lexicon()[word]] = mp.mfcc(a)
    lesson.hear(seg, None)
    ranked, out = sorted(lesson.cands, key=lambda c: lesson.scores.get(c, 9e9)), []
    for c in ranked:                                   # different spellings can sound the same: keep one of each
        if any(mp.dtw(lesson.audio[c], lesson.audio[o["say"]]) < mp.SAME for o in out):
            continue
        out.append({"say": c, "distance": round(lesson.scores[c], 3)})
        if len(out) >= 4:
            break
    return {"word": word, "now": dj.lexicon().get(word, word), "tries": out}


# ---- the page's view ------------------------------------------------------------------------

def view():
    lex = dj.learned()
    words = sorted(((w, e) for w, e in lex.items() if re.search("[؀-ۿ]", w)),
                   key=lambda kv: (kv[1].get("count", 0), kv[1].get("last", "")), reverse=True)[:40]
    st = dj.style()
    return {"entries": entries()[:80], "concepts": CONCEPTS,
            "style": {"notes": st.get("notes", []), "updated": st.get("updated"), "count": st.get("count", 0)},
            "studying": studying(),
            "words": [{"word": w, "meaning": e.get("meaning", ""), "count": e.get("count", 0)} for w, e in words],
            "lexicon": dj.lexicon()}
