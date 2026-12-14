"""Masoud's learned voice: he learns HOW you talk from your voice, not from the letters.

The Teach page keeps your recordings. Whisper's transcript plays no part here: Whisper writes
Tunisian Derja down badly, and letters can't carry the way you say a word anyway. Instead:

  - How a sentence is said (your Derja sounds, your rhythm, your tune, the words you stretch or
    swallow) comes from your recordings. Chatterbox's T3 model listens to ~6 s of your voice as
    speech tokens, with no transcript at all, and says new sentences the same way.
  - What he sounds like stays HIM: the S3Gen decoder gets the timbre from a clip of his usual voice
    (or yours, if you pick "my voice").
  - Echo: one of your recordings said back in his voice, exactly as you said it (voice conversion:
    your speech tokens, his timbre).
  - Each mood has its own way: what you recorded for "Celebrate good news" teaches his happy voice,
    "Comfort someone who is sad" his sad one; everything else is his everyday way of talking.

It runs in its own Python (3.11 + torch CPU + chatterbox-tts + onnxruntime, all MIT), because the
talker's Python has no torch. masoud_live starts it when his voice is set to "learned" (Teach page:
"He talks: Like you") and there is memory to spare, and talks to it over HTTP:

    python masoud_voicelab.py --serve --parent <pid>      # http://127.0.0.1:8767, quits with the talker
    python masoud_voicelab.py --say "شبيك؟" --out x.wav   # one sentence with what he learned (test)

Speed on this PC (i7-6500U, 2 cores, no GPU): T3's transformer runs in ONNX Runtime with 4-bit
weights, ~22 tokens/s (= about real time; torch fp32 did 5.5); S3Gen decodes at ~2.3x real time.
A line takes about 3.5x its length when the PC is idle, more when it is busy; masoud_learned_voice
gives each line a time budget and Hedi says it if the budget runs out. Memory: ~1.5-2 GB (lean load).

Setup (once, about 3.6 GB of downloads on the drive you choose):
    py -3.11 -m venv D:\\masoud\\voicelab\\venv
    D:\\masoud\\voicelab\\venv\\Scripts\\pip install --extra-index-url https://download.pytorch.org/whl/cpu -r tools\\voicelab-requirements.txt
masoud_live finds the venv next to his home folder (D:\\masoud\\voicelab when MASOUD_HOME is
D:\\masoud\\home) or at MASOUD_VOICELAB_PY; the models go to HF_HOME (D:\\masoud\\models\\hf here).
Everything stays on this PC: the models are downloaded once, your recordings never leave.
"""
import argparse
import ctypes
import io
import json
import os
import sys
import threading
import time
import wave
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

os.environ.setdefault("TQDM_DISABLE", "1")          # no progress bars in his log
os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")
sys.path.insert(0, str(Path(__file__).resolve().parent))   # started with -I: his tools folder, nothing else
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")   # Arabic lines in his log file
except (AttributeError, ValueError):
    pass

import masoud_home as mh  # noqa: E402  (his home folder; temp files there)

PORT = 8767
LEARNED = mh.HOME / "voice_learned"                 # conds_<mood>.pt + meta.json
MOODS = "nhsauzl?d"
# How strongly each mood is acted (Chatterbox "exaggeration": 0.5 = as recorded)
EXAGGERATION = {"n": 0.5, "h": 0.7, "s": 0.4, "a": 0.75, "u": 0.8, "z": 0.3, "l": 0.5, "?": 0.45, "d": 0.6}
PROMPT_S = 6.0          # T3 hears this much of your voice (its prompt is 150 tokens = 6 s)
# Speed on a 2-core laptop CPU (i7-6500U), 3.6 s of speech through S3Gen: Chatterbox's defaults
# (10 steps, CFG, 10 s timbre prompt) 42 s; 4 steps 18 s; + CFG off 11 s; + 4 s prompt 6.5 s.
# Speaker-embedding check: every variant still sounds like him (0.70-0.80) more than you (0.59-0.65).
# Live lines use the fast settings; echoes of your recordings (made once, in the background) the full ones.
FAST = {"timbre_s": 6.0, "steps": int(os.environ.get("MASOUD_VOICE_STEPS", "4")), "cfg": False}
FULL = {"timbre_s": 10.0, "steps": 10, "cfg": True}
THREADS = int(os.environ.get("MASOUD_VOICE_THREADS", "4"))      # 4 beat 2 on 2 cores + hyper-threading
CFG = float(os.environ.get("MASOUD_VOICE_CFG", "0"))      # T3: 0 = one pass per token (twice as fast on CPU)


_flow_cfg = threading.local()


def install_flow_switch():
    """S3Gen's flow solver always runs a second, unconditional pass (CFG); let each call choose."""
    from chatterbox.models.s3gen import flow_matching as fm
    full = fm.ConditionalCFM.solve_euler

    def solve(self, x, t_span, mu, mask, spks, cond, meanflow=False):
        if getattr(_flow_cfg, "on", True):
            return full(self, x, t_span, mu, mask, spks, cond, meanflow)
        B, in_dtype = x.size(0), x.dtype
        for t, r in zip(t_span[:-1], t_span[1:]):          # one pass per step: half the work
            dxdt = self.estimator.forward(x=x, mask=mask, mu=mu, t=t.expand(B), spks=spks, cond=cond,
                                          r=r.expand(B) if meanflow else None)
            x = x + (r - t) * dxdt
        return x.to(in_dtype)
    fm.ConditionalCFM.solve_euler = solve


def log(*a):
    print(time.strftime("%H:%M:%S"), "voicelab:", *a, flush=True)


# ---- the models ------------------------------------------------------------------------------

class Voice:
    def __init__(self):
        self.m = None
        self.error = None
        self.lock = threading.Lock()        # one generation at a time
        self.conds = {}                     # mood -> Conditionals (your way + his timbre, short prompt: fast)
        self.gen_ref = None                 # S3Gen timbre, full prompt (echoes)
        self.meta = {}
        self.lm = None                      # onnxruntime session of T3's transformer (4-bit), if found

    def load(self):
        try:
            import torch
            torch.set_num_threads(THREADS)
            from chatterbox.mtl_tts import ChatterboxMultilingualTTS
            t = time.time()
            self.lm = load_onnx_lm()
            if self.lm is not None:
                self.m = load_lean()                 # without the 2 GB torch transformer ONNX replaces
            else:
                try:                                 # downloaded already: no network at all
                    os.environ["HF_HUB_OFFLINE"] = "1"
                    self.m = ChatterboxMultilingualTTS.from_pretrained("cpu")
                except Exception:
                    os.environ.pop("HF_HUB_OFFLINE", None)
                    log("downloading the voice model (about 3 GB, once)")
                    self.m = ChatterboxMultilingualTTS.from_pretrained("cpu")
            install_flow_switch()
            log(f"model ready in {time.time() - t:.0f} s (talking model: {'ONNX 4-bit' if self.lm else 'torch fp32'}, "
                f"peak memory {peak_commit_gb():.1f} GB)")
            self.restore()
            if self.conds:
                t = time.time()
                self.say("أهلا.")                    # first call sets everything up (49 s once in torch)
                log(f"warmed up in {time.time() - t:.0f} s")
        except Exception as e:
            self.error = f"{e.__class__.__name__}: {e}"
            log("could not load the model:", self.error)

    @property
    def ready(self):
        return self.m is not None

    # ---- what he learned from your voice ----

    def restore(self):
        from chatterbox.mtl_tts import Conditionals
        try:
            self.meta = json.loads((LEARNED / "meta.json").read_text(encoding="utf-8"))
            self.conds = {k: Conditionals.load(LEARNED / f"conds_{MOODS.index(k)}.pt") for k in self.meta.get("moods", [])}
            self.gen_ref = torch_load(LEARNED / "gen_full.pt") if (LEARNED / "gen_full.pt").exists() else None
            log(f"learned voice restored: {self.meta.get('clips', 0)} recordings, {self.meta.get('seconds', 0)} s of you")
        except (OSError, ValueError, KeyError) as e:
            self.meta, self.conds = {}, {}
            if not isinstance(e, FileNotFoundError):
                log("learned voice not restored:", e)

    def learn(self, clips, masoud_ref, timbre="masoud"):
        """clips: [{"path", "mood"}] newest first (your Teach recordings, 16 kHz WAVs);
        masoud_ref: a clip of his usual voice (his timbre). Builds one way of talking per mood."""
        import librosa
        import numpy as np
        import torch
        from chatterbox.mtl_tts import Conditionals
        from chatterbox.models.t3.modules.cond_enc import T3Cond
        from chatterbox.models.s3tokenizer import S3_SR
        from chatterbox.models.s3gen import S3GEN_SR

        m = self.m
        audio = []
        for c in clips:
            try:
                x, _ = librosa.load(c["path"], sr=S3_SR)
            except Exception:
                continue
            x = trim(x, S3_SR)
            if len(x) >= S3_SR * 0.4:
                audio.append((c.get("mood") or "n", x))
        if not audio:
            return self.forget()
        with self.lock, torch.inference_mode():
            # who is talking (the voice encoder's embedding), from all of your recordings
            embs = []
            for _, x in audio:
                try:
                    embs.append(m.ve.embeds_from_wavs([x], sample_rate=S3_SR))
                except Exception:
                    pass
            ve = torch.from_numpy(np.concatenate(embs)).mean(0, keepdim=True)
            # what he sounds like
            if timbre == "owner":
                own = joined([x for _, x in audio], S3_SR, FULL["timbre_s"])
                ref24 = librosa.resample(own, orig_sr=S3_SR, target_sr=S3GEN_SR)
            else:
                ref24, _ = librosa.load(masoud_ref, sr=S3GEN_SR)
                ref24 = trim(ref24, S3GEN_SR)
            gen = m.s3gen.embed_ref(ref24[: int(FAST["timbre_s"] * S3GEN_SR)], S3GEN_SR, device="cpu")
            gen_full = m.s3gen.embed_ref(ref24[: int(FULL["timbre_s"] * S3GEN_SR)], S3GEN_SR, device="cpu")
            # how he says things, per mood: that mood's recordings first, then the everyday ones
            conds, have = {}, sorted({md for md, _ in audio})
            for mood in MOODS:
                order = ([x for md, x in audio if md == mood] + [x for md, x in audio if md == "n" and mood != "n"]
                         + [x for md, x in audio if md not in (mood, "n")])
                prompt = joined(order, S3_SR, PROMPT_S)
                tok, _ = m.s3gen.tokenizer.forward([prompt[: int(PROMPT_S * S3_SR)]], max_len=m.t3.hp.speech_cond_prompt_len)
                conds[mood] = Conditionals(T3Cond(speaker_emb=ve, cond_prompt_speech_tokens=torch.atleast_2d(tok),
                                                  emotion_adv=EXAGGERATION[mood] * torch.ones(1, 1, 1)), gen)
            LEARNED.mkdir(parents=True, exist_ok=True)
            for mood, c in conds.items():
                c.save(LEARNED / f"conds_{MOODS.index(mood)}.pt")
            torch.save(gen_full, LEARNED / "gen_full.pt")
            seconds = round(sum(len(x) for _, x in audio) / S3_SR, 1)
            self.meta = {"clips": len(audio), "seconds": seconds, "moods": list(MOODS), "taught_moods": have,
                         "timbre": timbre, "t": round(time.time()),
                         "version": f"{len(audio)}-{seconds}-{timbre}-{round(time.time())}"}
            (LEARNED / "meta.json").write_text(json.dumps(self.meta), encoding="utf-8")
            self.conds, self.gen_ref = conds, gen_full
        log(f"learned your way of talking from {len(audio)} recordings ({seconds} s), moods {''.join(have)}, timbre {timbre}")
        return self.meta

    def forget(self):
        with self.lock:
            self.conds, self.gen_ref, self.meta = {}, None, {}
            for f in LEARNED.glob("*"):
                try:
                    f.unlink()
                except OSError:
                    pass
        return {}

    # ---- talking ----

    def say(self, text, mood="n", deadline=None):
        """Text (Arabic letters) -> 24 kHz float samples, said your way, in his voice.
        deadline: seconds the talker will wait; past it the work stops (it said it with Hedi already)."""
        import torch
        cond = self.conds.get(mood) or self.conds.get("n")
        if cond is None:
            raise RuntimeError("he has not learned your voice yet")
        t = time.time()
        stop = t + deadline if deadline else None
        if not self.lock.acquire(timeout=deadline or -1):
            raise TimeoutError("busy with another line")
        try:
            with torch.inference_mode():
                tokens = self.t3_tokens(cond, text, stop)
                t3s = time.time() - t
                wav = self.decode(tokens, cond.gen, FAST)
        finally:
            self.lock.release()
        log(f"said {len(wav) / 24000:.1f} s in {time.time() - t:.1f} s (T3 {t3s:.1f} s, {len(tokens)} tokens)")
        return wav

    def echo(self, path):
        """One of your recordings -> his voice saying it exactly as you did."""
        import librosa
        import torch
        from chatterbox.models.s3tokenizer import S3_SR
        if self.gen_ref is None:
            raise RuntimeError("he has not learned your voice yet")
        x, _ = librosa.load(path, sr=S3_SR)
        x = trim(x, S3_SR)
        with self.lock, torch.inference_mode():
            tokens, _ = self.m.s3gen.tokenizer(torch.from_numpy(x).float()[None])   # as ChatterboxVC does
            return self.decode(tokens, self.gen_ref, FULL)

    def t3_tokens(self, cond, text, stop=None):
        return self.t3_onnx(cond, text, stop) if self.lm is not None else self.t3_torch(cond, text, stop)

    def t3_onnx(self, cond, text, stop=None):
        """T3 with its transformer in ONNX Runtime, 4-bit weights: 22 tokens/s on this CPU, against
        5.5 for torch fp32 (one token = 40 ms of speech: about real time). Torch still builds the
        embeddings (your voice's conditioning, the text, each new speech token) exactly as before.
        ONNX gives no attention maps, so Chatterbox's alignment checker (which ends multilingual speech
        on time) can't run: greedy decoding said every word right (Whisper), then trailed off into
        near-silence and never picked EOS. But EOS climbs into the top 150 tokens 0.2-0.4 s after the
        last word (it ranks 500-6000 while talking), so 3 steps in a row there end the line."""
        import numpy as np
        import torch
        import torch.nn.functional as F
        from chatterbox.mtl_tts import punc_norm
        t3 = self.m.t3
        tt = self.m.tokenizer.text_to_tokens(punc_norm(text), language_id="ar")
        tt = F.pad(F.pad(tt, (1, 0), value=t3.hp.start_text_token), (0, 1), value=t3.hp.stop_text_token)
        start = t3.hp.start_speech_token * torch.ones_like(tt[:, :1])
        embeds, _ = t3.prepare_input_embeds(t3_cond=cond.t3, text_tokens=tt, speech_tokens=start, cfg_weight=0)
        bos = t3.speech_emb(torch.tensor([[t3.hp.start_speech_token]])) + t3.speech_pos_emb.get_fixed_embedding(0)
        x = torch.cat([embeds, bos], dim=1).numpy().astype(np.float32)
        names = [i.name for i in self.lm.get_inputs() if i.name.startswith("past_key_values")]
        past = {n: np.zeros((1, 16, 0, 64), np.float32) for n in names}
        mask = np.ones((1, x.shape[1]), np.int64)
        ids, got, sil, near = [t3.hp.start_speech_token], [], 0, 0
        eos = t3.hp.stop_speech_token
        sure = SURE_PER_CHAR * len(text)             # tokens before the sentence can be over
        for i in range(int(15 + CAP_PER_CHAR * len(text))):
            if stop and time.time() > stop:
                raise TimeoutError("too slow, stopped")
            out = self.lm.run(None, {"inputs_embeds": x, "attention_mask": mask, **past})
            for n, val in zip(names, out[1:]):
                past[n] = val
            logits = torch.from_numpy(out[0][0, -1, :].copy())
            near = near + 1 if int((logits > logits[eos]).sum()) <= EOS_RANK else 0   # it "thinks" of ending
            prev = torch.tensor([t for t in ids if t != SIL_TOKEN])   # silence may repeat: that's how a line ends
            s = logits[prev]
            logits[prev] = torch.where(s < 0, s * 2.0, s / 2.0)       # repetition penalty 2.0 (1.2 looped)
            nxt = int(torch.argmax(logits))
            ids.append(nxt)
            if nxt == t3.hp.stop_speech_token:
                break
            got.append(nxt)
            sil = sil + 1 if nxt == SIL_TOKEN else 0
            if len(got) >= sure and (sil >= SIL_RUN or near >= EOS_NEAR):
                break
            x = (t3.speech_emb(torch.tensor([[nxt]])) + t3.speech_pos_emb.get_fixed_embedding(i + 1)).numpy().astype(np.float32)
            mask = np.ones((1, mask.shape[1] + 1), np.int64)
        while got and got[-1] == SIL_TOKEN:          # no trailing silence to decode
            got.pop()
        log(f"  T3 {len(got)} tokens for {len(text)} letters, ended by "
            f"{'EOS' if ids[-1] == eos else 'silence' if sil >= SIL_RUN else 'its end in sight' if near >= EOS_NEAR else 'the cap'}")
        toks = torch.tensor(got + [SIL_TOKEN] * 3, dtype=torch.long)      # a short natural ending (as Turbo does)
        return toks[toks < 6561]

    def t3_torch(self, cond, text, stop=None):
        """Chatterbox's own T3 loop, with one pass per token when CFG is off (it always ran two), and
        with the alignment checker's hooks removed afterwards (they piled up on every call)."""
        import torch
        import torch.nn.functional as F
        from chatterbox.mtl_tts import punc_norm
        from chatterbox.models.t3.inference.alignment_stream_analyzer import AlignmentStreamAnalyzer
        from chatterbox.models.t3.inference.t3_hf_backend import T3HuggingfaceBackend
        from transformers.generation.logits_process import MinPLogitsWarper, RepetitionPenaltyLogitsProcessor

        t3 = self.m.t3
        B = 2 if CFG > 0 else 1
        tt = self.m.tokenizer.text_to_tokens(punc_norm(text), language_id="ar").to("cpu")
        tt = tt.repeat(B, 1)
        tt = F.pad(F.pad(tt, (1, 0), value=t3.hp.start_text_token), (0, 1), value=t3.hp.stop_text_token)
        start = t3.hp.start_speech_token * torch.ones_like(tt[:, :1])
        embeds, len_cond = t3.prepare_input_embeds(t3_cond=cond.t3, text_tokens=tt, speech_tokens=start, cfg_weight=CFG)
        tfmr = t3.tfmr
        try:
            asa = AlignmentStreamAnalyzer(tfmr, None, text_tokens_slice=(len_cond, len_cond + tt.size(-1)),
                                          alignment_layer_idx=9, eos_idx=t3.hp.stop_speech_token)
            model = T3HuggingfaceBackend(config=t3.cfg, llama=tfmr, speech_enc=t3.speech_emb,
                                         speech_head=t3.speech_head, alignment_stream_analyzer=asa)
            bos = t3.speech_emb(torch.tensor([[t3.hp.start_speech_token]])) + t3.speech_pos_emb.get_fixed_embedding(0)
            out = model(inputs_embeds=torch.cat([embeds, bos.expand(B, -1, -1)], dim=1), past_key_values=None,
                        use_cache=True, output_attentions=True, output_hidden_states=True, return_dict=True)
            past = out.past_key_values
            ids = torch.tensor([[t3.hp.start_speech_token]])
            min_p, rep = MinPLogitsWarper(min_p=0.05), RepetitionPenaltyLogitsProcessor(penalty=2.0)
            got = []
            max_new = min(1000, 40 + 4 * len(text))         # 25 tokens/s of speech, ~2 per letter: no babbling
            for i in range(max_new):
                if stop and time.time() > stop:
                    raise TimeoutError("too slow, stopped")
                lg = out.logits[:, -1, :]
                logits = lg[0:1] + CFG * (lg[0:1] - lg[1:2]) if B == 2 else lg[0:1]
                logits = asa.step(logits, next_token=ids[0, -1].item())
                logits = rep(ids, logits) / 0.8
                logits = min_p(ids, logits)
                nxt = torch.multinomial(torch.softmax(logits, dim=-1), num_samples=1)
                ids = torch.cat([ids, nxt], dim=1)
                if nxt.item() == t3.hp.stop_speech_token:
                    break
                got.append(nxt)
                emb = t3.speech_emb(nxt) + t3.speech_pos_emb.get_fixed_embedding(i + 1)
                out = model(inputs_embeds=emb.expand(B, -1, -1), past_key_values=past,
                            output_attentions=True, output_hidden_states=True, return_dict=True)
                past = out.past_key_values
        finally:
            for layer in tfmr.layers:
                layer.self_attn._forward_hooks.clear()
        tokens = torch.cat(got, dim=1)[0] if got else torch.zeros(0, dtype=torch.long)
        return tokens[tokens < 6561]                     # speech tokens only (drop_invalid_tokens)

    def decode(self, tokens, gen, how):
        _flow_cfg.on = how["cfg"]
        wav, _ = self.m.s3gen.inference(speech_tokens=tokens.long(), ref_dict=gen, n_cfm_timesteps=how["steps"])
        wav = wav.squeeze(0).cpu().numpy()
        return self.m.watermarker.apply_watermark(wav, sample_rate=24000)   # Chatterbox's inaudible watermark


LM_REPO = "onnx-community/chatterbox-multilingual-ONNX"
LM_FILES = ("onnx/language_model_q4.onnx", "onnx/language_model_q4.onnx_data")     # 354 MB
SIL_TOKEN = 4299        # S3Gen's silence token
SIL_RUN = 8             # 0.32 s of silence ends the line...
SURE_PER_CHAR = 2.2     # ...once it has this many tokens per letter (a whole line measured 2.9-3.3)
CAP_PER_CHAR = 3.6      # never more than this (no EOS, no silence: it trails off into noise)
EOS_RANK, EOS_NEAR = 150, 3   # EOS in the top 150 for 3 steps in a row: the line is said


def load_onnx_lm():
    """T3's transformer as ONNX (4-bit) from onnx-community, or None (then torch fp32 is used)."""
    if os.environ.get("MASOUD_VOICE_LM", "onnx") != "onnx":
        return None
    try:
        import onnxruntime as ort
        from huggingface_hub import hf_hub_download
    except ImportError:
        log("onnxruntime not installed: the talking model runs in torch (4x slower)")
        return None
    try:
        try:
            paths = [hf_hub_download(LM_REPO, f, local_files_only=True) for f in LM_FILES]
        except Exception:
            log("downloading the fast talking model (354 MB, once)")
            paths = [hf_hub_download(LM_REPO, f) for f in LM_FILES]
        so = ort.SessionOptions()
        so.intra_op_num_threads = THREADS
        so.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
        return ort.InferenceSession(paths[0], so, providers=["CPUExecutionProvider"])
    except Exception as e:
        log("ONNX talking model failed, using torch:", e)
        return None


MODEL_FILES = ["ve.pt", "t3_mtl23ls_v2.safetensors", "s3gen.pt", "grapheme_mtl_merged_expanded_v1.json",
               "conds.pt", "Cangjie5_TC.json"]


def load_lean():
    """Chatterbox multilingual without its 2 GB torch transformer (ONNX runs it). Stock loading
    builds T3 (2 GB, random), then loads another 2 GB copy of its weights, then S3Gen the same way:
    over 4 GB at the peak, which this PC (full C:, no room for the page file to grow) can't spare.
    Here T3 is built on the meta device (no memory) and gets only its 20 small non-transformer
    tensors; S3Gen's weights are memory-mapped from the file."""
    import torch
    from huggingface_hub import snapshot_download
    from safetensors import safe_open
    from chatterbox.mtl_tts import REPO_ID, ChatterboxMultilingualTTS
    from chatterbox.models.s3gen import S3Gen
    from chatterbox.models.t3 import T3
    from chatterbox.models.t3.modules.t3_config import T3Config
    from chatterbox.models.tokenizers import MTLTokenizer
    from chatterbox.models.voice_encoder import VoiceEncoder
    try:
        ckpt = Path(snapshot_download(REPO_ID, allow_patterns=MODEL_FILES, local_files_only=True))
    except Exception:
        log("downloading the voice model (about 1.1 GB without the transformer, once)")
        ckpt = Path(snapshot_download(REPO_ID, allow_patterns=[f for f in MODEL_FILES if not f.startswith("t3_")] +
                                      ["t3_mtl23ls_v2.safetensors"]))
    ve = VoiceEncoder()
    ve.load_state_dict(torch.load(ckpt / "ve.pt", map_location="cpu", weights_only=True))
    ve.eval()
    with torch.device("meta"):
        t3 = T3(T3Config.multilingual())
    with safe_open(str(ckpt / "t3_mtl23ls_v2.safetensors"), "pt") as f:
        state = {k: f.get_tensor(k) for k in f.keys() if not k.startswith("tfmr.")}
    t3.load_state_dict(state, strict=False, assign=True)
    t3.tfmr.layers = torch.nn.ModuleList()
    left = [n for n, x in list(t3.named_parameters()) + list(t3.named_buffers()) if x.is_meta and not n.startswith("tfmr.")]
    if left:
        raise RuntimeError(f"lean T3: not loaded: {left[:5]}")
    t3.eval()
    s3gen = S3Gen()
    s3gen.load_state_dict(torch.load(ckpt / "s3gen.pt", map_location="cpu", weights_only=True, mmap=True), assign=True)
    s3gen.eval()
    tok = MTLTokenizer(str(ckpt / "grapheme_mtl_merged_expanded_v1.json"))
    return ChatterboxMultilingualTTS(t3, s3gen, ve, tok, "cpu")


def peak_commit_gb():
    """This process's peak committed memory (what can push Windows out of memory)."""
    if os.name != "nt":
        return 0.0

    class PMC(ctypes.Structure):
        _fields_ = ([("cb", ctypes.c_ulong), ("PageFaultCount", ctypes.c_ulong)]
                    + [(n, ctypes.c_size_t) for n in ("PeakWorkingSetSize", "WorkingSetSize", "QuotaPeakPagedPoolUsage",
                                                      "QuotaPagedPoolUsage", "QuotaPeakNonPagedPoolUsage",
                                                      "QuotaNonPagedPoolUsage", "PagefileUsage", "PeakPagefileUsage")])
    c = PMC()
    c.cb = ctypes.sizeof(c)
    ctypes.windll.psapi.GetProcessMemoryInfo(ctypes.c_void_p(-1), ctypes.byref(c), c.cb)   # -1: this process
    return c.PeakPagefileUsage / 1e9


def torch_load(path):
    import torch
    return torch.load(path, map_location="cpu", weights_only=True)


def trim(x, sr):
    """Cut the silence before and after the talking (20 ms frames, -26 dB below the loudest)."""
    import numpy as np
    hop = sr // 50
    n = len(x) // hop
    if n < 3:
        return x
    rms = np.sqrt(np.mean(x[: n * hop].reshape(n, hop) ** 2, axis=1))
    on = np.nonzero(rms > max(rms.max() * 0.05, 1e-4))[0]
    if not len(on):
        return x[:0]
    a, b = max(0, on[0] - 2), min(n, on[-1] + 6)
    return x[a * hop: b * hop]


def joined(clips, sr, seconds):
    """Recordings one after another with short pauses, until there are `seconds` of them."""
    import numpy as np
    out, have, gap = [], 0, np.zeros(int(sr * 0.15), np.float32)
    for x in clips:
        out += [x, gap]
        have += len(x) + len(gap)
        if have >= sr * seconds:
            break
    while out and have < sr * seconds:           # too little of you yet: say it again
        out += out[: max(2, len(out))]
        have *= 2
    return np.concatenate(out).astype(np.float32) if out else np.zeros(0, np.float32)


def wav_bytes(x, sr=24000):
    import numpy as np
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes((np.clip(x, -1, 1) * 32767).astype("<i2").tobytes())
    return buf.getvalue()


# ---- the HTTP side (the talker on this PC only) --------------------------------------------------

class Handler(BaseHTTPRequestHandler):
    voice: Voice = None

    def log_message(self, *a):
        pass

    def send(self, code, body, kind="application/json"):
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        try:
            self.send_response(code)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
        except (ConnectionAbortedError, ConnectionResetError, BrokenPipeError):
            pass                                  # the talker stopped waiting (busy loading, too slow): fine

    def ok_host(self):
        return self.headers.get("Host", "").split(":")[0] in ("127.0.0.1", "localhost") and not self.headers.get("Origin")

    def do_GET(self):
        if not self.ok_host():
            return self.send(403, {"error": "forbidden"})
        v = self.voice
        if self.path == "/health":
            return self.send(200, {"ready": v.ready, "error": v.error, "learned": v.meta})
        self.send(404, {"error": "not found"})

    def do_POST(self):
        if not self.ok_host():
            return self.send(403, {"error": "forbidden"})
        v = self.voice
        try:
            body = json.loads(self.rfile.read(min(int(self.headers.get("Content-Length") or 0), 200000)) or b"{}")
        except ValueError:
            return self.send(400, {"error": "bad json"})
        if not v.ready:
            return self.send(503, {"error": v.error or "loading"})
        try:
            if self.path == "/learn":
                clips = [c for c in body.get("clips", []) if Path(str(c.get("path", ""))).is_file()]
                return self.send(200, v.learn(clips, body.get("masoud"), body.get("timbre", "masoud")))
            if self.path == "/forget":
                return self.send(200, v.forget())
            if self.path == "/say":
                text = str(body.get("text", "")).strip()[:400]
                if not text:
                    return self.send(400, {"error": "nothing to say"})
                deadline = float(body.get("deadline") or 0) or None
                return self.send(200, wav_bytes(v.say(text, str(body.get("mood") or "n")[:1], deadline)), "audio/wav")
            if self.path == "/echo":
                path = str(body.get("path", ""))
                if not Path(path).is_file():
                    return self.send(400, {"error": "no such recording"})
                return self.send(200, wav_bytes(v.echo(path)), "audio/wav")
        except TimeoutError as e:
            return self.send(504, {"error": str(e)})
        except RuntimeError as e:
            return self.send(409, {"error": str(e)})
        except Exception as e:
            log("failed:", repr(e))
            return self.send(500, {"error": f"{e.__class__.__name__}: {e}"})
        self.send(404, {"error": "not found"})




def watch_parent(pid):
    """Quit when the talker that started us is gone (no orphan holding 4 GB of RAM)."""
    if os.name != "nt" or not pid:
        return
    k = ctypes.windll.kernel32
    h = k.OpenProcess(0x00100000, False, pid)                       # SYNCHRONIZE
    if not h:
        os._exit(0)

    def wait():
        k.WaitForSingleObject(h, 0xFFFFFFFF)
        log("the talker is gone: bye")
        os._exit(0)
    threading.Thread(target=wait, daemon=True).start()


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--serve", action="store_true", help=f"run the voice server on 127.0.0.1:{PORT}")
    ap.add_argument("--port", type=int, default=PORT)
    ap.add_argument("--parent", type=int, help="quit when this process ends (the talker)")
    ap.add_argument("--say", help="say one sentence with what he learned")
    ap.add_argument("--mood", default="n")
    ap.add_argument("--out", default="voicelab_say.wav")
    args = ap.parse_args()
    watch_parent(args.parent)          # normal priority: the talker (above normal) still streams first
    v = Voice()
    if args.serve:
        Handler.voice = v
        srv = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
        threading.Thread(target=v.load, daemon=True).start()
        log(f"listening on 127.0.0.1:{args.port}")
        srv.serve_forever()
        return
    if args.say:
        v.load()
        if not v.ready:
            sys.exit(v.error)
        Path(args.out).write_bytes(wav_bytes(v.say(args.say, args.mood)))
        print("wrote", args.out)
        return
    ap.print_help()


if __name__ == "__main__":
    main()
