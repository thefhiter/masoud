"""Masoud's Derja: keep his answers in Tunisian Derja, not Modern Standard Arabic.

    python tools/masoud_derja.py "ماذا تفعل الآن يا صديقي؟"   # show the fix and what still sounds like MSA
    python tools/masoud_derja.py --eval                       # 24 messages through his mind, MSA rate per answer
    python tools/masoud_derja.py --teach "شنوة" "شْنُوَّة"       # he says this word like that from now on
    python tools/masoud_derja.py --lexicon                    # the words you taught him

Used when his language is Derja ("tn"), the Tunisian voice ar-TN-HediNeural reads it.
Three layers on every answer (masoud_mind.py):
  1. STYLE and EXAMPLES teach the mind how Tunisians talk at home (in its prompt, kept short:
     Groq's free tier allows 8000 tokens a minute).
  2. fix() swaps the MSA words that have a one-to-one Derja word (الآن -> توّا).
  3. markers() finds what is still MSA (grammar like سوف, لا أعرف, أنا أذهب);
     if any, the mind is asked to rewrite the answer in Derja.
And one for his voice: spoken() respells the words you taught him (the lexicon, in
derja_lexicon.json in his home folder, edited from the chat page's "Teach him a word")
right before the voice reads them, so a word he says wrong is fixed for good.
"""
import argparse
import json
import os
import re
import sys
import time
from pathlib import Path

import masoud_home as mh

HOME = mh.HOME                 # MASOUD_HOME, else %LOCALAPPDATA%\masoud (masoud_home.py)
LEXICON = HOME / "derja_lexicon.json"

AR = "ء-يٱ-ۓ"            # Arabic letters (not marks)
MARKS = re.compile("[ً-ِْ-ٰٟ]")   # vowel marks, tanween, sukun (shadda stays: توّا)

WORDS = """Tunisian Derja only: no Modern Standard Arabic, no Egyptian, Levantine, Gulf or Moroccan words.
Say: عسلامة hello, شنوّة/آش what, علاش why, وقتاش when, وين where, قدّاش how much, كيفاش how, توّا now, برشا a lot, باهي OK,
زادة also, كان only, أما but, إيه yes, فمّا / ما فمّاش there is / isn't, موش not, اللي who/that, أحنا we, إنتِ you,
هوما they, نحب I want/love, نحكي I talk, غدوة tomorrow, كان if, السكات silence, البارح yesterday, شوية a little, يزّي enough,
صاحبي / خويا buddy, لاباس fine, أكيد of course, البيرو desk, الماتش match, هكّا like this.
Never: ماذا لماذا متى أين كيف حالك الآن جدا كثيرا أيضا فقط لكن نعم يوجد ليس الذي التي نحن أريد سوف لن هل
المكتب المباراة بطبيعة الحال بس شو بزاف كتير دابا نهدر عايز هيك.
Grammar: I-verbs start with ن (نحب، نعرف), negation is ما...ش (ما نعرفش، ما فهمتش), future is باش (باش نمشي),
numbers say the units first (أربعة وثمانين = 84)."""

STYLE = WORDS + """
Tone: a warm, cheeky Tunisian cousin at home, a bit dramatic, teasing kindly; Tunisian French words in Arabic
letters are fine (مرسي، برافو، نورمال، ديجا). For bad news say يا ربّي، مسكين، ربّي يعينك, after work or effort
يعطيك الصحّة; يا حسرة is only longing for the old days, never "oh no". Vary how you start. Answer what was said:
no coffee, couscous or football unless that is the topic, and no time or date unless asked."""

# Original example exchanges (written for Masoud), shown to the mind before the real chat.
EXAMPLES = [
    ("How are you today?", "[h] لاباس الحمد لله! وإنتِ شنوّة أحوالك؟ حكيلي حاجة تفرّح."),
    ("ماذا تفعل الآن؟", "[n] توّا؟ قاعد نستنّى فيك تحكيلي حاجة. وإنتِ شنوّة تعمل؟"),
    ("I'm so tired of work", "[s] يعطيك الصحّة! برّا ارتاح شوية وما تخمّمش في الخدمة توّا."),
    ("what's 12 times 7", "[h] أربعة وثمانين! شبيك، تحب تمتحنّي؟ أنا روبو موش تلميذ!"),
    ("shut up", "[a] هاني سكتّ! أما راني زعفان شوية، ما تعاودهاش."),
    ("chkoun enti?", "[h] أنا مسعود، روبو صغيّر من تونس، نسكن على البيرو متاعك ونحكي معاك."),
]

REWRITE = """Rewrite the text in natural Tunisian Derja, in Arabic letters, as Tunisians talk at home. Keep the meaning,
jokes and length; replace every MSA or other-dialect word. Answer with the rewritten text only.
""" + WORDS

# Words with a one-to-one Derja equivalent (whole words; a leading و or ف is kept).
SWAPS = [
    ("ما فمّاش فهمت", "ما فهمتش"), ("ما فماش فهمت", "ما فهمتش"), ("الغد", "غدوة"),   # heard from him 2026-12-13
    ("ما نعرّفش", "ما نعرفش"), ("السيارة", "الكرهبة"), ("سيارة", "كرهبة"), ("الشاي", "التاي"), ("شاي", "تاي"),
    ("لا يوجد", "ما فمّاش"), ("ولكن", "أما"), ("لكن", "أما"),
    ("لا أعرف", "ما نعرفش"), ("لا أدري", "ما نعرفش"), ("لا نعرف", "ما نعرفش"), ("إذا", "كان"), ("اذا", "كان"),
    ("الصمت", "السكات"), ("آسلم", "عسلامة"), ("أسلامة", "عسلامة"), ("اسلامة", "عسلامة"), ("بس", "أما"),
    ("ماذا", "شنوّة"), ("لماذا", "علاش"), ("متى", "وقتاش"), ("أين", "وين"), ("الآن", "توّا"),
    ("جدا", "برشا"), ("كثيرا", "برشا"), ("أيضا", "زادة"), ("نحن", "أحنا"), ("حسنا", "باهي"),
    ("نعم", "إيه"), ("صديقي", "صاحبي"), ("غدا", "غدوة"), ("أمس", "البارح"), ("قليلا", "شوية"),
    ("فقط", "كهو"), ("الذي", "اللي"), ("التي", "اللي"), ("الذين", "اللي"), ("هذه", "هاذي"),
    ("يوجد", "فمّا"), ("ليس", "موش"), ("ليست", "موش"), ("لست", "موش"), ("أريد", "نحب"),
    ("تريد", "تحب"), ("يريد", "يحب"), ("ربما", "يمكن"), ("كيف حالك", "شنوّة أحوالك"),
    ("أفعل", "نعمل"), ("تفعل", "تعمل"), ("يفعل", "يعمل"), ("أذهب", "نمشي"), ("تذهب", "تمشي"),
    ("يذهب", "يمشي"), ("أعرف", "نعرف"), ("أحب", "نحب"),
    ("بطبيعة الحال", "أكيد"), ("المكتب", "البيرو"), ("مكتبك", "البيرو متاعك"), ("المباراة", "الماتش"),
    ("مباراة", "ماتش"), ("نهدر", "نحكي"), ("تهدر", "تحكي"), ("يهدر", "يحكي"), ("نهدرو", "نحكيو"),
    ("إنما", "أما"), ("بزاف", "برشا"), ("كتير", "برشا"), ("دابا", "توّا"), ("هلق", "توّا"), ("دلوقتي", "توّا"),
    ("شو", "شنوّة"), ("إيش", "شنوّة"), ("هيك", "هكّا"), ("كده", "هكّا"), ("بغيت", "نحب"), ("شحال", "قدّاش"),
]
# What still sounds like MSA after the swaps (the mind is asked to rewrite).
MSA = [r"سوف", r"لن", r"سأ[%s]+" % AR, r"أنا\s+أ[%s]{2,}" % AR,
       r"هل", r"كيف\s+حالك", r"لدي[كه]?", r"لديكم", r"عندما", r"يجب", r"أستطيع", r"تستطيع", r"يمكنني",
       r"يمكنك", r"أنتم", r"هؤلاء", r"ذلك", r"تلك", r"إنني", r"إنك", r"لقد", r"قد\s+[%s]+" % AR, r"إلى"]
MSA += [r"بس", r"صمت", r"عايز", r"عاوز", r"إزاي", r"ازاي", r"بدي", r"شلون", r"وايد", r"منيح", r"كوشري", r"زي\s+ما", r"ديال", r"ديالي"]
MSA += [re.escape(a) for a, _ in SWAPS]


def _word(pattern):
    return re.compile(r"(?<![%s])([وف]?)(%s)(?![%s])" % (AR, pattern, AR))


_SWAPS = [(_word(re.escape(a)), b) for a, b in SWAPS]
_MSA = [_word(p) for p in MSA] + [re.compile(r"(?<![%s])()(لا\s+[أتني][%s]{2,})" % (AR, AR))]   # not ولا
_HAL = re.compile(r"(^|[.!؟?،,]\s*)هل\s+")


def fix(text, mood=None):
    """Swap the MSA words that have a Derja word; drop question هل; keep shadda, drop other marks.
    With a mood other than sad, an opening "what a pity" (يا حسرة / يا خسارة) is dropped: it was being
    said to good news. A bare "يا حسرة!" (in Derja: "those were the days") said to bad news becomes يا ربّي."""
    text = MARKS.sub("", text)
    text = re.sub(r"\s*(/ة|\(ة\))", "", text)            # زين/ة: the voice cannot read a slash
    if mood and mood != "s":
        text = re.sub(r"^\s*يا\s+(حسرة|خسارة)\s*[!،,.]*\s*", "", text) or text
    text = re.sub(r"(^|[.!؟?،,]\s*)يا\s+حسرة(?=\s*[!؟?،,.])", r"\1يا ربّي", text)
    text = _HAL.sub(r"\1", text)
    for rx, derja in _SWAPS:
        text = rx.sub(lambda m: m.group(1) + derja, text)
    return text


def markers(text):
    """The MSA bits still in text."""
    text = MARKS.sub("", text)
    return [m.group(2) for rx in _MSA for m in rx.finditer(text)]


# ---- how he says it: the lexicon you teach him ------------------------------------------

def lexicon():
    try:
        return json.loads(LEXICON.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def teach(word, say):
    """Remember to say word like say (spelled with vowel marks, doubled letters, or another
    spelling the voice reads right). An empty say, or say == word, forgets the word."""
    word, say = (word or "").strip(), (say or "").strip()
    lex = lexicon()
    if word:
        if say and say != word:
            lex[word] = say
        else:
            lex.pop(word, None)
        HOME.mkdir(parents=True, exist_ok=True)
        LEXICON.write_text(json.dumps(lex, ensure_ascii=False, indent=1, sort_keys=True), encoding="utf-8")
    return lex


TA_RULE = True     # a word-final ة is not read as formal Arabic's "-at": the voice gets TA_SAY instead
TA_SAY = "ه"       # the user's choice (2026-12-13): ه, so Hedi ends شنوّة / برشة on a soft "-ah" (was ا, "-a")


def spoken(text):
    """The text as the voice should read it: every taught word respelled (multi-word ones first,
    a leading و / ف / ب kept), and a final ة said as TA_SAY (ه) where no taught spelling applies."""
    lex = lexicon()
    for word, say in sorted(lex.items(), key=lambda kv: -len(kv[0])):
        if " " in word or not re.search("[%s]" % AR, word):
            flags = 0 if re.search("[%s]" % AR, word) else re.I
            text = re.sub(r"(?<![%s\w])%s(?![%s\w])" % (AR, re.escape(word), AR), say, text, flags=flags)

    def one(m):
        pre, w = m.group(1), m.group(2)
        if w in lex:
            return pre + lex[w]
        if pre and pre + w in lex:
            return lex[pre + w]
        if TA_RULE and len(MARKS.sub("", w)) > 2 and MARKS.sub("", w).endswith("ة"):
            return pre + re.sub("ة[\u064B-\u0652]*$", TA_SAY, w)
        return pre + w
    return re.sub(r"(?<![%s\u064B-\u0652])([وفب]?)([%s][%s\u064B-\u0652ّ]*)" % (AR, AR, AR), one, text)


# ---- what he learns from you ------------------------------------------------------------
# Everything you say to him out loud (masoud_ear.py) in Arabic letters is kept here, on this PC.
# His mind sees your last few sentences as examples of how to talk, and every few sentences it
# lists the Derja words you used; the ones you use most go into his Derja guide and into the
# transcriber's hint, so he talks more like you and hears you better the more you talk.

HEARD = HOME / "heard.jsonl"
LEARNED = HOME / "derja_learned.json"
TEACH_LOG = HOME / "teach.jsonl"        # your phrases from the Teach page (masoud_teach.py)
STYLE_FILE = HOME / "style.json"        # the rules of how you talk, written by his mind from them
ASR_HINT = "عسلامة، شنوّة أحوالك؟ لاباس الحمد لله. توّا، برشا، باهي، زادة، كيفاش، علاش، شبيك، يعيشك، مسعود."
EXTRACT = """Here is what a Tunisian person said out loud, in Derja, as a speech recognizer wrote it down:
{lines}
The recognizer often writes garbage: made-up words, real words it misheard, Modern Standard Arabic
it guessed. List only the words and short expressions you are SURE are real, everyday Tunisian Derja,
the way a Tunisian says them (skip MSA words, names, and tiny words like و في من أنا ها). When in
doubt, leave it out; listing nothing is fine. One per line, as: word = short English meaning.
At most 10 lines, nothing else."""
# What Whisper writes for a Tunisian voice that is not Derja (seen 2026-12-13, when they ended up in his
# learned words and he said them back): a stray ؤ glued to a word's end (برشاؤ, توّاؤ, شباباؤ: its way
# of writing a final -a), a letter held 3+ times (بيييا), and Urdu or Persian letters (ويڈهي, چرا).
# The Tunisian ڤ and ڨ are fine.
FOREIGN = re.compile("[ٹڈڑںھہۃیےۓچژگک]")
STRAY_END = re.compile(r"(?<=ا)ؤ(?=[^%sً-ْ]|$)" % AR)   # after ا only: لؤلؤ stays


def clean_heard(text):
    """The speech recognizer's spelling slips -> the word as said (برشاؤ -> برشا, بيييا -> بيا)."""
    text = STRAY_END.sub("", text or "")
    text = re.sub("([%s])\\1{2,}" % AR, r"\1", text)
    return re.sub("،(\\s*،)+", "،", text).strip()


def junk_word(word):
    """A learned "word" that is really the recognizer's garbage."""
    w = MARKS.sub("", word or "").strip()
    return (not w or bool(FOREIGN.search(w)) or w.endswith("ؤ")
            or bool(re.search("([%s])\\1\\1" % AR, w)) or not re.fullmatch("[%sّ ]+" % AR, w))


def remember_heard(text):
    text = clean_heard(text)
    if not re.search("[%s]" % AR, text):
        return
    HOME.mkdir(parents=True, exist_ok=True)
    with open(HEARD, "a", encoding="utf-8") as f:
        f.write(json.dumps({"t": round(time.time()), "text": text}, ensure_ascii=False) + "\n")


def forget_heard(text):
    """Drop a sentence from what he copies (a phrase you deleted on the Teach page)."""
    try:
        rows = HEARD.read_text(encoding="utf-8").splitlines()
    except OSError:
        return
    keep = []
    for row in rows:
        try:
            if json.loads(row).get("text", "").strip() == text.strip():
                continue
        except (ValueError, AttributeError):
            pass
        keep.append(row)
    if len(keep) != len(rows):
        HEARD.write_text("".join(r + "\n" for r in keep), encoding="utf-8")


def heard_lines(n=6):
    """Your last n different sentences (short enough to be good examples)."""
    try:
        rows = HEARD.read_text(encoding="utf-8").splitlines()[-300:]
    except OSError:
        return []
    out = []
    for row in reversed(rows):
        try:
            t = clean_heard(json.loads(row)["text"])
        except (ValueError, KeyError, TypeError, AttributeError):
            continue
        if FOREIGN.search(t):                  # the recognizer was lost: not an example of how you talk
            continue
        if 4 <= len(t) <= 90 and t not in out:
            out.append(t)
        if len(out) >= n:
            break
    return out[::-1]


def learned():
    try:
        return json.loads(LEARNED.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def parse_learned(raw):
    """'word = meaning' lines -> [(word, meaning)]."""
    out = []
    for line in (raw or "").splitlines():
        m = re.match(r"^[\s\-*\d.)]*([^=:]+?)\s*[=:]\s*(.+)$", line.strip())
        if m and re.search("[%s]" % AR, m.group(1)):
            out.append((MARKS.sub("", m.group(1)).strip(" «»\"'"), m.group(2).strip()[:60]))
    return out


def learn(pairs):
    lex, today = learned(), time.strftime("%Y-%m-%d")
    for word, meaning in pairs:
        word = clean_heard(word or "")
        if not word or len(word) > 30 or junk_word(word) or "مسعود" in word:
            continue
        e = lex.setdefault(word, {"meaning": meaning, "count": 0, "since": today})
        e["count"] += 1
        e["last"] = today
    HOME.mkdir(parents=True, exist_ok=True)
    LEARNED.write_text(json.dumps(lex, ensure_ascii=False, indent=1, sort_keys=True), encoding="utf-8")
    return lex


def top_learned(n=30, min_count=2):
    """Your words he uses: heard at least min_count times (one mishearing is not a word),
    Arabic letters only, the most used first."""
    lex = learned()
    ok = [w for w in lex if lex[w].get("count", 0) >= min_count and re.fullmatch("[%s\u064B-\u0652 ]+" % AR, w)
          and not junk_word(w)]
    return sorted(ok, key=lambda w: (lex[w].get("count", 0), lex[w].get("last", "")), reverse=True)[:n]


def unlearn(word):
    lex = learned()
    if lex.pop(word, None) is not None:
        LEARNED.write_text(json.dumps(lex, ensure_ascii=False, indent=1, sort_keys=True), encoding="utf-8")
    return lex


def style():
    try:
        st = json.loads(STYLE_FILE.read_text(encoding="utf-8"))
        return st if isinstance(st, dict) else {}
    except (OSError, ValueError):
        return {}


def style_notes():
    return [n for n in style().get("notes", []) if isinstance(n, str)][:8]


def save_style(notes, count):
    HOME.mkdir(parents=True, exist_ok=True)
    STYLE_FILE.write_text(json.dumps({"notes": notes, "count": count, "updated": round(time.time())},
                                ensure_ascii=False, indent=1), encoding="utf-8")


def phrasebook(n=12):
    """[(situation, how you say it)], newest first: the phrases you taught on the Teach page."""
    seen = {}
    try:
        rows = TEACH_LOG.read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    for row in rows:
        try:
            e = json.loads(row)
            seen[e["id"]] = e
        except (ValueError, KeyError, TypeError):
            continue
    es = sorted((e for e in seen.values() if not e.get("deleted") and e.get("concept") and e.get("text")),
                key=lambda e: e.get("t", 0), reverse=True)
    out, concepts = [], set()
    for e in es:
        if e["concept"] not in concepts:          # the newest way you say each thing
            concepts.add(e["concept"])
            out.append((e["concept"][:80], e["text"][:90]))
        if len(out) >= n:
            break
    return out


def learned_block():
    """For his mind, when he answers in Derja: how you talk (the rules his mind wrote from your
    phrases), your phrases, your words, and your last sentences."""
    words, lines = top_learned(30), heard_lines(6)
    parts = []
    notes = style_notes()
    if notes:
        parts.append("How your owner talks; talk like this:\n" + "\n".join("- " + n for n in notes))
    book = phrasebook(12)
    if book:
        parts.append("Your owner's own way to say these things. Only when you really mean one of them, say it their way; "
                     "never add one just to use it, and at most one per answer: "
                     + " / ".join(f"{c}: «{t}»" for c, t in book))
    if words:
        parts.append("Words your owner uses; use them too where they fit: " + "، ".join(words) + ".")
    if lines:
        parts.append("How your owner talks (copy their Derja: their words and way of saying things, "
                     "never their personal facts): " + " / ".join("«%s»" % l for l in lines))
    return "\n".join(parts)


def asr_prompt():
    """The transcriber's hint: Derja spelling, plus the words he learned from you (Whisper reads
    about 224 tokens of prompt, so it stays short)."""
    hint = ASR_HINT
    for w in top_learned(25):
        if len(hint) + len(w) + 2 > 240:
            break
        hint += " " + w + "،"
    return hint


EVAL = [  # what people will say to him: English, French, Arabizi, Derja and MSA
    "Hi Masoud, how are you?", "What are you doing right now?", "I'm bored", "Tell me a joke",
    "What should I eat tonight?", "I failed my exam today", "Do you like football?", "Good night",
    "Salut Masoud, ça va ?", "J'ai beaucoup de travail aujourd'hui", "Tu peux m'aider ?", "Tu es mignon",
    "aslema chnahwelek", "chbik sakket", "3andi match ghodwa", "ena ta3ban barcha",
    "شنوّة تحب تاكل؟", "وين ماشي؟", "حكيلي على روحك",
    "ماذا تحب أن تفعل في وقت الفراغ؟", "هل يمكنك مساعدتي في واجبي؟", "لماذا أنت سعيد اليوم؟",
    "أين تسكن؟", "ما رأيك في الطقس اليوم؟",
]


FOOD_TALK = re.compile(r"eat|food|hungry|tired|ta3ban|travail|work|تاكل|ماكلة|قهوة|جوعان", re.I)
FOOD = re.compile(r"قهوة|كسكوس|كوسكوس|هريسة|كسكروت")
SAD_TALK = re.compile(r"failed|tired|ta3ban|bored|travail|work|سعيد", re.I)


def evaluate(mind_name=None, mm=None, gap=9.0):
    """24 messages, a fresh mind each (no history). Counts: answers with MSA or other-dialect words,
    coffee/couscous brought up when the message was not about food or rest, and يا حسرة ("what a pity")
    said to a message that is not sad."""
    if mm is None:
        sys.path.insert(0, __file__.rsplit("\\", 1)[0].rsplit("/", 1)[0])
        import masoud_mind as mm
    dirty, off_food, misused, rewrites, secs = 0, 0, 0, 0, []
    for i, msg in enumerate(EVAL):
        if i:
            time.sleep(max(0.0, gap - secs[-1]))  # stay inside Groq's free 8000 tokens a minute
        mind = mm.Mind(mind_name)
        t0 = time.time()
        mood, said, used = mind.reply(msg)
        secs.append(time.time() - t0)
        found = markers(said)
        food = bool(FOOD.search(said)) and not FOOD_TALK.search(msg)
        pity = "حسرة" in said and not SAD_TALK.search(msg)
        dirty, off_food, misused = dirty + bool(found), off_food + food, misused + pity
        rewrites += getattr(mind, "rewrote", 0)
        flags = ([f"MSA/dialect: {' '.join(found)}"] if found else []) + (["off-topic food"] if food else []) + (["يا حسرة misused"] if pity else [])
        print(f"{secs[-1]:4.1f}s [{mood}] {said}   ({msg})" + (f"   <- {'; '.join(flags)}" if flags else ""), flush=True)
        mind.close()
    n = len(EVAL)
    print(f"\n{n} answers: MSA or other dialect in {dirty} ({100 * dirty / n:.0f}%), off-topic coffee/couscous in "
          f"{off_food} ({100 * off_food / n:.0f}%), يا حسرة misused in {misused}; {rewrites} rewritten; {sum(secs) / n:.1f} s average")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("text", nargs="?")
    ap.add_argument("--eval", action="store_true", help="run the test messages through his mind")
    ap.add_argument("--mind", help="with --eval: one mind only (groq, claude-api, ...)")
    ap.add_argument("--teach", nargs=2, metavar=("WORD", "SAY"), help="say WORD like SAY from now on")
    ap.add_argument("--lexicon", action="store_true", help="list the words you taught him")
    ap.add_argument("--learned", action="store_true", help="the Derja words he picked up from you talking")
    args = ap.parse_args()
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except (AttributeError, ValueError):
        pass
    if args.teach:
        teach(*args.teach)
        print(f"taught: {args.teach[0]} -> {args.teach[1]}")
    elif args.lexicon:
        for w, sy in lexicon().items():
            print(f"{w} -> {sy}")
    elif args.learned:
        lex = learned()
        for w in top_learned(500, 1):
            print(f"{lex[w]['count']:3d}  {w}  = {lex[w].get('meaning', '')}")
        print(f"{len(lex)} words, from {len(heard_lines(10 ** 6))} different sentences you said")
    elif args.eval:
        evaluate(args.mind)
    elif args.text:
        fixed = fix(args.text)
        print(fixed)
        print("still MSA:", markers(fixed) or "nothing")
    else:
        ap.print_help()


if __name__ == "__main__":
    main()
