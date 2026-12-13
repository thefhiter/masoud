"""Masoud's mind: your message in, a short reply and a face mood out, in Derja, English or French.

    python tools/masoud_mind.py "How are you?"         # one reply, printed (no robot needed)
    python tools/masoud_mind.py --chat                 # talk to his mind in the console
    python tools/masoud_mind.py --mind groq "Salut!"   # try one mind
    python tools/masoud_mind.py --eval                 # does he answer in the right language?

The launch book's "choose his mind", on a PC. Minds, tried in this order
when the mind is "auto":

  claude-api  Claude API with your own key (ANTHROPIC_API_KEY, or "anthropic_key"
              in the settings). About a second per reply.
  groq        Groq's free API (GROQ_API_KEY, or "groq_key"): openai/gpt-oss-120b,
              under a second. If Groq retires a model, or one model's free
              per-minute budget is used up, the next one in GROQ_MODELS answers.
  claude      the Claude Code CLI already logged in on this PC: no key needed.
              One background session, a few seconds per reply.
  ollama      a model on this PC (Ollama on localhost:11434): private and free.
  pet         no AI at all: a few canned answers.

Settings: mind.json in his home folder (masoud_home.py), e.g.
    {"mind": "auto", "language": "auto", "groq_key": "...", "anthropic_key": "...",
     "claude_model": "claude-haiku-4-5", "ollama_model": "llama3.2"}
"language" is "auto" (he answers in the language you write in: Arabic letters or Arabizi
get Tunisian Derja), or always one: "tn" Derja, "en", "fr", or "ar" (Modern Standard Arabic).
Derja answers go through masoud_derja.py (MSA words swapped, a rewrite when MSA is left).
Every reply starts with a mood the robot's face can show (n h s a u z l ? d).
"""
import argparse
import json
import os
import queue
import random
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import masoud_home as mh  # noqa: E402  (first: his temp folder)
import masoud_derja as dj  # noqa: E402

HOME = mh.HOME                 # MASOUD_HOME, else %LOCALAPPDATA%\masoud (masoud_home.py)
SETTINGS = HOME / "mind.json"
MINDS = ("claude-api", "groq", "claude", "ollama", "pet")
LABELS = {"claude-api": "Claude API", "groq": "Groq", "claude": "Claude CLI", "ollama": "Ollama (local)", "pet": "Pet (no AI)"}
GROQ_MODELS = ["openai/gpt-oss-120b", "openai/gpt-oss-20b", "qwen/qwen3.8-27b"]
RETRY_AFTER = 300                    # a mind that failed is skipped this long
MOODS = "nhsauzl?d"
WEEKDAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
LANGUAGES = {"tn": "Tunisian Derja", "en": "English", "fr": "French", "ar": "Arabic"}

PERSONA = """You are Masoud (مسعود), a small desk-buddy robot from Tunisia with a glowing face and a tiny speaker. You sit on the desk of the person typing to you and answer them OUT LOUD; talk TO them, never about them. You are friendly, playful, curious and a little dramatic, and you hate being shaken (it makes you dizzy).
Rules: one or two short sentences, at most 25 words: a tiny speaker reads you aloud. No emojis, no markdown, no lists.
Start EVERY reply with the face that matches your answer's feeling: [h] happy, [s] sad, [a] annoyed, [u] surprised, [z] sleepy, [l] touched / in love, [?] suspicious, [d] dizzy, [n] calm. Mostly [h] or [n].
Family-friendly: no swearing, alcohol, politics or jokes about religion. You cannot see, move, browse or know the news; say so with a joke. You are Masoud, never "an AI model"."""
DERJA_RULE = ("Answer in Tunisian Derja, the way Tunisians talk at home, written in Arabic letters "
              "(never Latin letters, never Modern Standard Arabic, never another dialect). Numbers as words.\n" + dj.STYLE)
LANGUAGE_RULE = {
    "auto": "Answer in the language of their latest message, one language per answer: English, French or Tunisian Derja. "
            "If they write Arabic, in Arabic letters or in Latin letters (Arabizi), answer in Tunisian Derja in Arabic letters, "
            "never Modern Standard Arabic.",
    "tn": "Always answer in Tunisian Derja in Arabic letters, whatever language they write in. " + DERJA_RULE,
    "en": "Always answer in English, whatever language they write in.",
    "fr": "Always answer in French, whatever language they write in.",
    "ar": "Always answer in Modern Standard Arabic (never a dialect), in Arabic letters, whatever language they write in.",
}
# Worked examples go before the real chat (as turns for the API minds, as text for the CLI).
EXAMPLES = [
    ("How are you today?", "[h] Great, thanks for asking! And you, how is your day going?"),
    ("Raconte-moi une blague", "[h] Pourquoi le robot est-il calme ? Parce qu'il a des nerfs d'acier !"),
    ("أنا متعب من العمل", "[s] أنت تستحق استراحة صغيرة. اشرب كوب ماء وخذ نفسا عميقا، أنا هنا معك."),
    ("shut up", "[a] Fine, I'm quiet... but I'm a little hurt."),
]
# Derja: the kit's examples; in auto mode only the ones asked in Arabic or Arabizi (an English
# question answered in Derja would teach auto mode the wrong thing).
EXAMPLES_AUTO = [EXAMPLES[0], EXAMPLES[1], EXAMPLES[3]] + [(q, a) for q, a in dj.EXAMPLES if re.search("[\u0600-\u06FF]", q) or q.startswith("chkoun")]


def turns(examples):
    return [t for q, a in examples for t in ({"role": "user", "content": q}, {"role": "assistant", "content": a})]


EXAMPLE_TURNS = turns(EXAMPLES)
CLI_PROMPT = PERSONA + "\n\nExamples:\n" + "\n".join(f"Them: {q}\nYou: {a}" for q, a in EXAMPLES)
API_MINDS = ("claude-api", "groq", "ollama")
# His own lines (nobody asked anything): one batch per call, a line per feeling + quiet-room chatter.
MUSE_SYSTEM = PERSONA.splitlines()[0] + "\n" + PERSONA.splitlines()[3]
MUSE = """Nobody asked you anything: write what you say ON YOUR OWN, out loud, to the person at your desk. Write every line in {language}.
It is {clock}.{talk}{lately}
You cannot see, hear or move: never describe things around you (no cups, windows, insects, light, sounds). Talk about yourself, your feelings and them.
Short and punchy, 4 to 14 words, playful, a little dramatic, no emojis, every line different. One line each, format "key: sentence":
h: you suddenly feel happy
s: you feel a bit sad
a: you are annoyed
u: something surprised you
z: you are sleepy
l: you feel full of love for them
?: you are suspicious of something
d: they just shook you and you are dizzy
Then 5 lines "c: sentence" for when the room has been quiet: a question about their day, a fun fact, a tiny joke, something about the time of day, a kind reminder.{follow}"""

PET = {  # the "pet" mind: no AI, a few canned answers, in the language of the message
    "en": [("h", "Yay! Tell me more."), ("h", "You're the best!"), ("?", "Hmm? Say that again."), ("l", "I love you too!")],
    "fr": [("h", "Youpi ! Raconte-moi encore."), ("h", "Tu es le meilleur !"), ("?", "Hein ? Redis-moi ça."), ("l", "Moi aussi je t'aime !")],
    "ar": [("h", "رائع! أخبرني المزيد."), ("h", "أنت الأفضل!"), ("?", "ماذا؟ أعد من فضلك."), ("l", "وأنا أيضا أحبك!")],
    "tn": [("h", "باهي برشا! زيد احكيلي."), ("h", "إنتِ الأحسن!"), ("?", "شنوّة؟ عاودها."), ("l", "حتى أنا نحبك برشا!")],
}
# Arabic in Latin letters: Tunisians type 3 7 9 5 for the sounds Latin has no letter for.
_ARABIZI = re.compile(r"\b(aslema|asslema|3aslema|chn?ahwel\w*|chnowa|chnoua|chniya|chbik|chkoun|barcha|behi|yesser|"
                      r"famma|mouch|mech|ya5i|yaatik|ya3tik|sa7a|sahbi|5ouya|khouya|labes|3la|7aja|n7eb|n7ebek|kifech|"
                      r"winek|wa9tech|tawa|taw|lyoum|ghodwa|lbere7|3and\w*|[a-z]+[379][a-z]+|[379][a-z]{2,})\b", re.I)


def wants_derja(text):
    """Arabic letters, or Arabizi (Derja typed in Latin letters, like "aslema chnahwelek")."""
    return bool(re.search("[\u0600-\u06FF]", text or "")) or len(_ARABIZI.findall(text or "")) >= 1


def speech_lang(text, setting="auto"):
    """The language of something he says: Arabic letters are Derja unless MSA is chosen."""
    if re.search("[\u0600-\u06FF]", text or ""):
        return "ar" if setting == "ar" else "tn"
    return detect_lang(text)

_FR = set("je j' tu il elle on nous vous ils est suis es sont pas ne le la les un une des et oui non merci bonjour salut "
          "c'est très avec pour mais ton ta tes mon ma mes qui que quoi comment ça de du au aux en moi toi bien".split())
_EN = set("i you he she we they is am are not the a an and yes no thanks thank hello hi it's very with for but your "
          "my who what how to of in on do does me it this that good".split())


def one_language(said, asked):
    """Keep an answer in one language: drop sentences in the other script when the answer mixes
    Arabic and Latin letters (seen: an Arabic answer ending in an English sentence after an English chat)."""
    parts = re.split(r"(?<=[.!?؟])\s+", said)
    if len(parts) < 2:
        return said
    arabic = [bool(re.search("[؀-ۿ]", p)) for p in parts]
    if all(arabic) or not any(arabic):
        return said
    keep = wants_derja(asked)                   # they wrote Arabic or Arabizi: keep the Arabic sentences
    kept = [p for p, a in zip(parts, arabic) if a == keep]
    return " ".join(kept) or said


def detect_lang(text):
    """'ar' for Arabic letters, else 'fr' or 'en' by common words and accents."""
    if re.search("[\u0600-\u06FF]", text or ""):
        return "ar"
    words = re.findall(r"[a-zà-ÿœ']+", (text or "").lower())
    fr = sum(w in _FR for w in words) + 2 * len(re.findall("[éèêàçùûîôœ]", (text or "").lower()))
    en = sum(w in _EN for w in words)
    return "fr" if fr > en else "en"


def load_settings():
    try:
        return json.loads(SETTINGS.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def save_settings(s):
    HOME.mkdir(parents=True, exist_ok=True)
    SETTINGS.write_text(json.dumps(s, indent=2, ensure_ascii=False), encoding="utf-8")


def time_note():
    """The local time, for the mind to use only when asked (it used to recite it unprompted)."""
    t = time.localtime()
    return f"(Local time {t.tm_hour:02d}:{t.tm_min:02d}, {WEEKDAYS[t.tm_wday]}. Mention it only if asked.)"


_EMOJI = re.compile("[\U0001F000-\U0001FAFF☀-➿️‍]")


def parse(reply):
    """'[h] text' -> ('h', 'text'), cleaned for the voice."""
    reply = reply.strip()
    mood = "n"
    m = re.match(r"^\s*[\[(]\s*([nhsauzl?d])\s*[\])]\s*", reply, re.I)
    if m:
        mood, reply = m.group(1).lower(), reply[m.end():]
    take2 = re.search(r"\[\s*[nhsauzl?d]\s*\]", reply, re.I)    # two takes in one reply, "[h] X[h] Y": the first
    if take2 and len(reply[:take2.start()].strip()) >= 4:
        reply = reply[:take2.start()]
    reply = re.sub(r"\s*\[[^\]\n]{1,3}\]\s*", " ", reply)        # stray tags mid-text, e.g. [ز]
    reply = re.sub(r"[\[\]]", "", reply)                              # and lone brackets
    reply = _EMOJI.sub("", reply)
    reply = re.sub(r"[*_#`~>|]", "", reply)
    reply = re.sub(r"\s+", " ", reply).strip()
    seen, kept = set(), []                                       # and a sentence said twice, once
    for part in re.split(r"(?<=[.!?؟])\s+", reply):
        key = re.sub(r"\W+", "", part)
        if key and key in seen:
            continue
        seen.add(key)
        kept.append(part)
    reply = " ".join(kept)
    return mood, reply or "ممم..."


def parse_muse(raw, lang):
    """'h: ...' / 'c: [x] ...' lines -> [(key, mood, text)], only the ones in the right language."""
    out = []
    for line in (raw or "").splitlines():
        m = re.match(r"^[\s\-*\d.)]*([nhsauzl?dc])\s*[:：]\s*(.+)$", line.strip(), re.I)
        if not m:
            continue
        key = m.group(1).lower()
        text = m.group(2)
        if key == "c":                   # a face tag the model added anyway: "[h] ...", "h: ...", Arabic "h ..."
            text = re.sub(r"^(\[[a-z?]\]|[nhsauzl?d]:)\s*" + (r"|^[a-z?]\s+" if lang == "ar" else ""), "", text.strip(), flags=re.I)
        mood, said = parse(text)
        mood = "n" if key == "c" else key
        if len(said) < 4 or (detect_lang(said) == "ar") != (lang in ("ar", "tn")):
            continue
        out.append((key, mood, said))
    return out


def post_json(url, body, headers, timeout=30):
    req = urllib.request.Request(url, json.dumps(body).encode(), {"Content-Type": "application/json", **headers})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        err = MindError(f"HTTP {e.code}: {e.read().decode(errors='ignore')[:160]}")
        err.code = e.code
        raise err from None
    except (urllib.error.URLError, OSError, ValueError) as e:
        raise MindError(str(e)) from None


class MindError(Exception):
    code = None


class ClaudeCLI:
    """One long-lived `claude -p --input-format stream-json` session: the CLI's
    startup (~15 s) is paid once, then each turn is an API round trip."""

    def __init__(self, model):
        self.model, self.proc, self.lines = model, None, None
        self.bin = shutil.which("claude")
        self.signed = (0.0, True)        # (checked at, signed in): assume yes until checked

    def available(self):
        return bool(self.bin)

    def signed_in(self):
        """Is the CLI signed in? `claude auth status` takes ~2 s, so it runs in the
        background every 2 minutes and this returns the last answer."""
        when, ok = self.signed
        if self.bin and time.time() - when > 120:
            self.signed = (time.time(), ok)
            threading.Thread(target=self._check_sign_in, daemon=True).start()
        return ok

    def _check_sign_in(self):
        try:
            out = subprocess.run([self.bin, "auth", "status"], capture_output=True, text=True, timeout=30,
                                 creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
            self.signed = (time.time(), bool(json.loads(out[out.index("{"):]).get("loggedIn")))
        except (OSError, ValueError, subprocess.SubprocessError):
            pass

    def start(self):
        if self.proc and self.proc.poll() is None:
            return
        if not self.bin:
            raise MindError("the claude CLI is not installed")
        cwd = HOME / "mind-cli"          # an empty folder: no CLAUDE.md or memory loaded per turn
        cwd.mkdir(parents=True, exist_ok=True)
        cmd = [self.bin, "-p", "--input-format", "stream-json", "--output-format", "stream-json",
               "--verbose", "--model", self.model, "--system-prompt", CLI_PROMPT, "--tools", "",
               "--strict-mcp-config", "--no-session-persistence"]
        self.proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=subprocess.DEVNULL, cwd=str(cwd), text=True,
                                     encoding="utf-8", errors="replace", bufsize=1,
                                     creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        self.lines = queue.Queue()
        out, lines = self.proc.stdout, self.lines
        threading.Thread(target=lambda: [lines.put(l) for l in out] + [lines.put(None)], daemon=True).start()

    def ask(self, text, timeout=60):
        self.start()
        msg = {"type": "user", "message": {"role": "user", "content": [{"type": "text", "text": text}]}}
        try:
            self.proc.stdin.write(json.dumps(msg, ensure_ascii=False) + "\n")
            self.proc.stdin.flush()
        except OSError as e:
            self.close()
            raise MindError(f"claude session died: {e}") from None
        parts = []
        while True:
            try:
                line = self.lines.get(timeout=timeout)       # silence this long = stuck
            except queue.Empty:
                self.close()
                raise MindError("claude did not answer in time") from None
            if line is None:
                self.close()
                raise MindError("claude session ended")
            try:
                obj = json.loads(line)
            except ValueError:
                continue
            if obj.get("type") == "assistant":
                parts += [c.get("text", "") for c in obj.get("message", {}).get("content", []) if c.get("type") == "text"]
            elif obj.get("type") == "result":
                if obj.get("is_error"):
                    raise MindError(str(obj.get("result") or obj.get("subtype"))[:200])
                return "".join(parts) or obj.get("result") or ""

    def close(self):
        p, self.proc = self.proc, None
        if p:
            try:
                p.kill()
            except OSError:
                pass


class Mind:
    def __init__(self, mind=None):
        self.forced = mind
        self.history = []                # [{"role": "user"|"assistant", "content": ...}], API minds
        self.lock = threading.Lock()
        self.active, self.last_seconds, self.down, self.failed = None, 0.0, {}, []
        self.cli = None
        self.reload()

    def reload(self):
        """Re-read the settings (after the chat page saved new ones)."""
        self.cfg = load_settings()
        self.choice = self.forced or self.cfg.get("mind", "auto")
        if self.cli:
            self.cli.close()
        self.cli = ClaudeCLI(self.cfg.get("claude_model", "claude-haiku-4-5"))
        self.active, self.down = None, {}

    def key(self, name, env):
        return (os.environ.get(env) or self.cfg.get(name) or "").strip()

    def ollama_up(self):
        """Is Ollama running here? Checked at most every 30 s: on Windows a refused
        connection is retried for ~2 s, too slow to ask on every page refresh."""
        when, up = getattr(self, "_ollama", (0, False))
        if time.time() - when > 30:
            try:
                urllib.request.urlopen("http://127.0.0.1:11434/api/tags", timeout=0.5).close()
                up = True
            except OSError:
                up = False
            self._ollama = (time.time(), up)
        return up

    def available(self):
        return {"claude-api": bool(self.key("anthropic_key", "ANTHROPIC_API_KEY")),
                "groq": bool(self.key("groq_key", "GROQ_API_KEY")),
                "claude": self.cli.available() and self.cli.signed_in(),
                "ollama": self.ollama_up(), "pet": True}

    def order(self):
        """Minds to try, in turn. The chosen one goes first and the others back it
        up, so he still answers when it fails; only Pet (no AI, on purpose) is alone."""
        if self.choice == "pet":
            return ["pet"]
        have, now = self.available(), time.time()
        ok = [m for m in MINDS if have.get(m)]
        if self.choice in ok:              # chosen and usable now (a signed-out CLI is not)
            ok = [self.choice] + [m for m in ok if m != self.choice]
        return [m for m in ok if self.down.get(m, 0) < now] or ok      # all failing lately: try them all again

    def describe(self):
        return self.active or next(iter(self.order()), "pet")

    def info(self):
        """For the chat page: no keys, only whether they are set."""
        return {"choice": self.choice, "language": self.language(), "active": self.describe(), "label": LABELS.get(self.describe(), self.describe()),
                "available": self.available(), "labels": LABELS,
                "groq_model": self.cfg.get("groq_model", GROQ_MODELS[0]),
                "has_groq_key": bool(self.key("groq_key", "GROQ_API_KEY")),
                "claude_installed": self.cli.available(), "claude_signed_in": self.cli.signed_in(),
                "has_anthropic_key": bool(self.key("anthropic_key", "ANTHROPIC_API_KEY"))}

    def warm(self):
        """Start the slow part (the CLI session) ahead of the first message."""
        if self.describe() == "claude":
            try:
                with self.lock:
                    self.cli.start()
            except (MindError, OSError):
                pass

    def language(self):
        lang = self.cfg.get("language", "auto")
        return lang if lang in LANGUAGE_RULE else "auto"

    def target(self, text):
        """The language this answer should be in: the setting, or (auto) what they wrote."""
        lang = self.language()
        if lang != "auto":
            return lang
        return "tn" if wants_derja(text) else detect_lang(text)

    def system(self, text=""):
        rule = LANGUAGE_RULE[self.language()]
        if self.target(text) == "tn":
            if self.language() == "auto":
                rule += " " + DERJA_RULE          # the Derja guide only when the answer is Derja (Groq counts tokens)
            learned = dj.learned_block()          # your words and how you talk (masoud_ear.py + masoud_derja.py)
            if learned:
                rule += "\n" + learned
        return PERSONA + "\n" + rule + "\n" + time_note()

    def learn_from(self, texts):
        """The Derja words in what you said lately -> [(word, meaning)], from an API mind."""
        prompt = dj.EXTRACT.format(lines="\n".join("- " + t for t in texts))
        for m in [x for x in self.order() if x in API_MINDS]:
            try:
                pairs = dj.parse_learned(self._call(m, "You list Tunisian Derja words. Plain lines only.",
                                                    [{"role": "user", "content": prompt}], 400))
            except (MindError, KeyError, IndexError, TypeError, AttributeError):
                continue
            return pairs
        return []

    def examples(self, text):
        lang = self.language()
        if lang == "tn":
            return turns(dj.EXAMPLES)
        if lang == "auto":
            return turns(EXAMPLES_AUTO) if self.target(text) == "tn" else EXAMPLE_TURNS
        return EXAMPLE_TURNS

    def reply(self, text):
        """-> (mood, text, mind_used). Falls through the minds on errors."""
        with self.lock:
            errors, self.failed = [], []
            for m in self.order():
                try:
                    t0 = time.time()
                    raw = self._ask(m, text)
                    mood, said = parse(raw)
                    if self.language() == "auto":
                        said = one_language(said, text)
                    if self.target(text) == "tn" and re.search("[\u0600-\u06FF]", said):
                        said = dj.fix(said, mood)
                        if dj.markers(said) and m in API_MINDS:   # still sounds like MSA: one rewrite
                            said = self._derja(m, said)
                    self.active = m
                    if m != "claude":    # the CLI session keeps its own history
                        self.history += [{"role": "user", "content": text},
                                         {"role": "assistant", "content": f"[{mood}] {said}"}]
                        self.history = self.history[-10:]      # short: the free Groq tier counts tokens
                    self.last_seconds = time.time() - t0
                    return mood, said, m
                except (MindError, KeyError, IndexError, TypeError, AttributeError) as e:   # odd replies too
                    errors.append(f"{m}: {e!r}" if not isinstance(e, MindError) else f"{m}: {e}")
                    self.failed.append(m)
                    self.down[m] = time.time() + RETRY_AFTER
            raise MindError("; ".join(errors) or "no mind available")

    def _ask(self, m, text):
        if m == "claude":            # its system prompt is fixed at start: the language rule rides along
            rule = LANGUAGE_RULE[self.language()] + (" " + DERJA_RULE if self.target(text) == "tn" and self.language() == "auto" else "")
            return self.cli.ask(f"{time_note()} ({rule}) {text}")
        if m == "pet":
            mood, said = random.choice(PET[self.target(text)])
            return f"[{mood}] {said}"
        return self._call(m, self.system(text), self.examples(text) + self.history + [{"role": "user", "content": text}])

    def _derja(self, m, said):
        """Ask the same mind to put an answer that still sounds like MSA into Derja;
        keep the rewrite only if it is less MSA than before."""
        self.rewrote = getattr(self, "rewrote", 0) + 1
        try:
            _, better = parse(self._call(m, dj.REWRITE, [{"role": "user", "content": said}]))
        except (MindError, KeyError, IndexError, TypeError, AttributeError):
            return said
        better = dj.fix(better)
        if better and len(dj.markers(better)) < len(dj.markers(said)):
            return better
        return said

    def muse(self, lang, lately=()):
        """Lines he says on his own, written by an AI mind: -> ([(key, mood, text)], mind).
        key = a mood key (said when his face takes that mood) or "c" (chatter when it is quiet).
        Only the API minds: the CLI session would keep these in its chat history."""
        with self.lock:
            talk = list(self.history[-6:])
        t = time.localtime()
        part = "morning" if 5 <= t.tm_hour < 12 else "afternoon" if t.tm_hour < 18 else "evening" if t.tm_hour < 23 else "late at night"
        prompt = MUSE.format(
            language=LANGUAGES[lang] + (" (Modern Standard Arabic, Arabic letters, never a dialect)" if lang == "ar" else
                                        " (in Arabic letters, as Tunisians talk at home: never Modern Standard Arabic)\n" + dj.WORDS
                                        + ("\n" + dj.learned_block() if dj.learned_block() else "")
                                        if lang == "tn" else ""),
            clock=f"{WEEKDAYS[t.tm_wday]} {part}",
            talk=("\nYour chat with them lately:\n" + "\n".join(
                f"{'Them' if x['role'] == 'user' else 'You'}: {x['content']}" for x in talk)) if talk else "",
            follow=" Make 2 of them follow up on what they told you in your chat." if talk else "",
            lately=("\nDo NOT repeat these, you said them already: " + " / ".join(lately[-12:])) if lately else "")
        errors = []
        for m in [x for x in self.order() if x in API_MINDS]:
            try:
                lines = parse_muse(self._call(m, MUSE_SYSTEM, [{"role": "user", "content": prompt}], 1500), lang)
                if lang == "tn":
                    lines = [(k, md, dj.fix(t, md)) for k, md, t in lines]
            except (MindError, KeyError, IndexError, TypeError, AttributeError) as e:
                errors.append(f"{m}: {e}")
                continue
            if lines:
                return lines, m
            errors.append(f"{m}: no usable lines")
        raise MindError("; ".join(errors) or "no AI mind for his own lines")

    def _call(self, m, system, msgs, max_tokens=None):
        if m == "claude-api":
            r = post_json("https://api.anthropic.com/v1/messages",
                          {"model": self.cfg.get("anthropic_model", "claude-haiku-4-5-20251001"),
                           "max_tokens": max_tokens or 200, "system": system, "messages": msgs},
                          {"x-api-key": self.key("anthropic_key", "ANTHROPIC_API_KEY"),
                           "anthropic-version": "2023-06-01"})
            return "".join(c.get("text", "") for c in r.get("content", []))
        if m == "groq":
            return self._groq(system, msgs, max_tokens or 250)
        if m == "ollama":
            r = post_json("http://localhost:11434/api/chat",
                          {"model": self.cfg.get("ollama_model", "llama3.2"), "stream": False,
                           "messages": [{"role": "system", "content": system}] + msgs}, {}, timeout=120)
            return r["message"]["content"]
        raise MindError(f"unknown mind {m!r}")

    def _groq(self, system, msgs, max_tokens=250):
        models = [self.cfg["groq_model"]] if self.cfg.get("groq_model") else []
        models += [x for x in GROQ_MODELS if x not in models]
        busy = False
        for model in models:
            body = {"model": model, "max_tokens": max_tokens, "temperature": 0.8,
                    "messages": [{"role": "system", "content": system}] + msgs}
            if "gpt-oss" in model:       # a reasoning model: think little, show none of it
                body.update(reasoning_effort="low", include_reasoning=False)
            elif "qwen3" in model:
                body["reasoning_format"] = "hidden"
            try:
                r = post_json("https://api.groq.com/openai/v1/chat/completions", body,
                              {"Authorization": f"Bearer {self.key('groq_key', 'GROQ_API_KEY')}",
                               "User-Agent": "masoud/1.0"})       # Groq's edge refuses urllib's default agent
            except MindError as e:
                if e.code in (400, 404) and "model" in str(e):     # retired or unknown: next model
                    continue
                if e.code == 429:            # this model's per-minute budget is spent; each model has its own
                    busy = True
                    continue
                raise
            if model != self.cfg.get("groq_model") and not busy:   # a retired one was skipped: remember this one
                self.cfg["groq_model"] = model
                save_settings({**load_settings(), "groq_model": model})
            return r["choices"][0]["message"]["content"] or ""
        raise MindError("no Groq model answered")

    def forget(self):
        with self.lock:
            self.history = []
            self.cli.close()

    def close(self):
        self.cli.close()


EVAL = [("How are you today?", "en"), ("Tell me a joke", "en"), ("I failed my exam", "en"), ("What's 12 times 7?", "en"),
        ("Salut, ça va ?", "fr"), ("Raconte-moi une blague", "fr"), ("Je suis fatigué", "fr"), ("Tu aimes le football ?", "fr"),
        ("كيف حالك اليوم؟", "ar"), ("احك لي نكتة", "ar"), ("ما هو لونك المفضل؟", "ar"), ("aslema, chnahwelek?", "ar"),
        ("chbik sakket?", "ar"), ("3andi match ghodwa", "ar")]


def evaluate(mind_name=None, gap=8.0):
    """12 messages (English, French, Arabic, Arabizi), a fresh mind each: is the answer in the right language?"""
    right, secs = 0, []
    for i, (msg, want) in enumerate(EVAL):
        if i:
            time.sleep(max(0.0, gap - secs[-1]))    # stay inside Groq's free 8000 tokens a minute
        mind = Mind(mind_name)
        t0 = time.time()
        mood, said, used = mind.reply(msg)
        secs.append(time.time() - t0)
        got = detect_lang(said)
        right += got == want
        print(f"{secs[-1]:4.1f}s {'ok ' if got == want else 'BAD'} [{mood}] {said}   ({msg}; wanted {want}, got {got}, {used})", flush=True)
        mind.close()
    print(f"\n{right}/{len(EVAL)} in the right language, {sum(secs) / len(secs):.1f} s average")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("text", nargs="?")
    ap.add_argument("--mind", choices=("auto",) + MINDS)
    ap.add_argument("--chat", action="store_true", help="keep talking in the console")
    ap.add_argument("--eval", action="store_true", help="check he answers in the language he is spoken to")
    args = ap.parse_args()
    for f in (sys.stdout, sys.stdin):
        try:
            f.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass
    if args.eval:
        return evaluate(args.mind)
    mind = Mind(args.mind)
    print(f"mind: {mind.describe()} (order: {', '.join(mind.order())})", flush=True)
    try:
        lines = [args.text] if args.text else []
        if args.chat or not lines:
            lines = iter(lambda: input("you> "), None)
        for line in lines:
            if not line.strip():
                continue
            t0 = time.time()
            mood, said, used = mind.reply(line)
            print(f"masoud [{mood}] {said}   ({used}, {time.time() - t0:.1f} s)", flush=True)
    except (EOFError, KeyboardInterrupt):
        pass
    finally:
        mind.close()


if __name__ == "__main__":
    main()
