"""
Mirage's voice: what it says goes through here, one thing at a time on a thread of its own, with Mirage's own voice
(speech.py), the Windows voice or VoiceStudio.
"""

import collections
import json
import queue
import sys
import threading
import time
from array import array

from replies import Spoken
from settings import SYSTEM, log


# --------------------------------------------------------------------------- #
# Audio helpers
# --------------------------------------------------------------------------- #
def beep():
    try:
        if SYSTEM == "Windows":
            import winsound
            winsound.Beep(880, 110)
        else:
            sys.stdout.write("\a")
            sys.stdout.flush()
    except Exception:
        pass


# --------------------------------------------------------------------------- #
# VoiceStudio (local AI voices, https://github.com/debpalash/VoiceStudio)
# It serves an OpenAI-compatible speech API, by default on localhost:3900.
# --------------------------------------------------------------------------- #
VOICESTUDIO_PRESETS = ["alloy", "echo", "fable", "onyx", "nova", "shimmer"]


def _http(url, data=None, timeout=5.0):
    import urllib.request
    headers = {"Content-Type": "application/json"} if data is not None else {}
    body = json.dumps(data).encode() if data is not None else None
    req = urllib.request.Request(url, data=body, headers=headers, method="POST" if body else "GET")
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def voicestudio_check(base_url: str):
    """Returns (ok, [(id, name)], error_text)."""
    base = base_url.rstrip("/")
    try:
        _http(base + "/health", timeout=3)
    except Exception as e:
        return False, [], f"Not reachable at {base} ({e.__class__.__name__}). Is VoiceStudio open?"
    voices = []
    try:
        data = json.loads(_http(base + "/v1/audio/voices", timeout=5))
        items = data if isinstance(data, list) else (
            data.get("voices") or data.get("data") or data.get("profiles") or [])
        for it in items:
            if isinstance(it, str):
                voices.append((it, it))
            elif isinstance(it, dict):
                vid = it.get("id") or it.get("voice_id") or it.get("profile_id") or it.get("name")
                if vid:
                    voices.append((str(vid), str(it.get("name") or vid)))
    except Exception as e:
        log(f"Couldn't list VoiceStudio voices: {e}")
    return True, voices, ""


def voicestudio_speech(base_url: str, voice: str, text: str, speed: float) -> bytes:
    """Ask VoiceStudio to turn text into a WAV file (bytes)."""
    import urllib.error
    url = base_url.rstrip("/") + "/v1/audio/speech"
    payload = {"model": "tts-1", "voice": voice or "alloy", "input": text,
               "response_format": "wav", "speed": speed}
    try:
        return _http(url, payload, timeout=180)
    except urllib.error.HTTPError as e:
        if e.code in (400, 422):  # engine may not support speed; try without it
            payload.pop("speed")
            return _http(url, payload, timeout=180)
        raise


def wav_with_volume(wav: bytes, volume: float) -> bytes:
    """Scale 16-bit WAV audio by volume (0..1). Other formats are returned unchanged."""
    if volume >= 0.99:
        return wav
    import io
    import wave
    try:
        with wave.open(io.BytesIO(wav)) as w:
            params = w.getparams()
            frames = w.readframes(w.getnframes())
        if params.sampwidth != 2:
            return wav
        a = array("h", frames)
        for i in range(len(a)):
            a[i] = int(a[i] * volume)
        out = io.BytesIO()
        with wave.open(out, "wb") as w:
            w.setparams(params)
            w.writeframes(a.tobytes())
        return out.getvalue()
    except Exception:
        return wav


class Private(str):
    """Someone else's words, said because you asked to hear them: never kept as sound or written to the log."""


class Part(str):
    """A sentence of a reply that's still being written."""


END = object()  # in the queue: the reply is complete (or was cut off)


class Voice:
    """Text-to-speech on its own thread so listening never blocks."""

    def __init__(self, engine: "Engine"):
        self.engine = engine
        self.q: "queue.Queue" = queue.Queue()
        self.speaking = threading.Event()
        self.ready = threading.Event()
        self.voices: list = []  # [(id, name)]
        self._vs_cache: dict = {}
        self._vs_warned = False
        self._lv_warned = False
        self.interrupt = threading.Event()   # set when you talk over Mirage
        self.current = ""                    # what's being said right now
        self.said: "collections.deque" = collections.deque(maxlen=8)  # (text, when it finished)
        self._hushed = -1                    # the command whose reply was cut off
        self.more = threading.Event()        # more of the reply is coming: between sentences it's still talking
        threading.Thread(target=self._run, daemon=True, name="mirage-tts").start()

    def cut(self):
        """Stop talking right away, and drop anything still waiting to be said."""
        self.interrupt.set()
        self._hushed = self.engine._cmd_n
        try:
            while True:
                if self.q.get_nowait() is None:
                    self.q.put(None)
                    break
        except queue.Empty:
            pass
        self.more.clear()
        self.q.put(END)  # what's playing sees interrupt and ends itself (speech.Sound)

    @property
    def last_end(self) -> float:
        return self.said[-1][1] if self.said else 0.0

    def keeps(self, text) -> bool:
        """Whether this line may be kept as a sound file: only the handful Mirage says most (Engine.COMMON_LINES)."""
        return not isinstance(text, Private) and text in self.engine.COMMON_LINES

    def quote(self, heard) -> str:
        """What the microphone heard, for the log. Just after private words it may be those coming back."""
        lately = [text for text, t in list(self.said) if time.time() - t < 30] + [self.current]
        return "(private)" if any(isinstance(t, Private) for t in lately) else repr(heard)

    def recent_text(self, seconds=4.0) -> str:
        """What Mirage is saying or said in the last few seconds (to tell its own echo from you)."""
        now = time.time()
        return " ".join(text for text, t in list(self.said) + [(self.current, now)] if text and now - t <= seconds)

    def _run(self):
        tts, default_voice, current = None, None, None
        try:
            import pyttsx3
            tts = pyttsx3.init()
            self.voices = [(v.id, v.name) for v in tts.getProperty("voices")]
            default_voice = current = tts.getProperty("voice")
        except Exception as e:
            log(f"Text-to-speech unavailable ({e}); replies will only be shown.")
        self.ready.set()
        while True:
            text = self.q.get()
            if text is None:
                break
            if text is END:
                self._ended()
                continue
            cfg = self.engine.cfg
            self.speaking.set()
            self.current = text
            if self.interrupt.is_set():  # cut off: this was left over
                self._finish(text)
                continue
            self.engine.set_status("speaking")
            if isinstance(text, Part):
                self.engine.emit("caption", str(text))  # its subtitle shows as it's said
            spoken = False
            if cfg.get("voice_engine") == "voicestudio":
                spoken = self._speak_voicestudio(text, cfg)
            elif cfg.get("voice_engine") == "mirage":
                spoken = self._speak_kokoro(text)
            if tts and not spoken:
                try:
                    tts.setProperty("rate", int(cfg.get("voice_rate", 185)))
                    tts.setProperty("volume", max(0.0, min(1.0, float(cfg.get("voice_volume", 1.0)))))
                    want = cfg.get("voice_id") or default_voice
                    if want and want != current:
                        tts.setProperty("voice", want)
                        current = want
                    self.engine.emit("speech_started", text)  # the subtitles go at speaking pace from here
                    tts.say(text)
                    tts.runAndWait()
                except Exception as e:
                    log(f"TTS error: {e}")
            self._finish(text)

    def _finish(self, text):
        self.said.append((text, time.time()))
        self.current = ""
        if self.q.empty() and not self.more.is_set():
            self._ended()

    def _ended(self):
        """Nothing more to say for now."""
        if not self.interrupt.is_set() and self.speaking.is_set():
            time.sleep(0.3)  # let the echo die out before listening again
        self.interrupt.clear()
        if self.q.empty() and not self.more.is_set() and self.speaking.is_set():
            self.speaking.clear()
            self.engine.done_speaking()

    def sounding(self) -> bool:
        """Mirage's voice is in the room (or just about to be). Between sentences of a reply that's still being written it's
        quiet, so you can be heard."""
        return self.speaking.is_set() and (not self.more.is_set() or bool(self.current) or not self.q.empty()
                                           or time.time() - self.last_end < 0.4)

    def say_part(self, text):
        """A sentence of a reply that's still being written. Say it, and stay ready for the next; end_parts() ends it."""
        if not text or (threading.current_thread().name == "mirage-worker" and self._hushed == self.engine._cmd_n):
            return  # cut off
        if self.engine.cfg.get("speak_replies", True):
            self.more.set()
            self.speaking.set()
            self.q.put(Part(text))

    def end_parts(self):
        """The reply is complete."""
        if self.more.is_set():
            self.more.clear()
            self.q.put(END)

    def _speak_voicestudio(self, text, cfg) -> bool:
        if SYSTEM != "Windows":
            return False
        try:
            import winsound
            url = cfg.get("voicestudio_url") or "http://localhost:3900"
            voice = cfg.get("voicestudio_voice") or ""
            speed = round(max(0.5, min(2.0, int(cfg.get("voice_rate", 185)) / 185)), 2)
            key = (url, voice, speed, text)
            wav = self._vs_cache.get(key)
            if wav is None:
                wav = voicestudio_speech(url, voice, text, speed)
                if len(text) <= 40 and not isinstance(text, Private):  # remember short, repeated lines like "Yes?"
                    if len(self._vs_cache) > 60:
                        self._vs_cache.clear()
                    self._vs_cache[key] = wav
            wav = wav_with_volume(wav, float(cfg.get("voice_volume", 1.0)))
            self.engine.emit("speech_started", text)
            winsound.PlaySound(wav, winsound.SND_MEMORY)
            if self._vs_warned:
                self._vs_warned = False
                self.engine.emit("system", "VoiceStudio is back - using its voice again.")
            return True
        except Exception as e:
            log(f"VoiceStudio speech failed: {e}")
            if not self._vs_warned:
                self._vs_warned = True
                self.engine.emit("system", "Couldn't reach VoiceStudio, so I'm using the Windows voice for now. "
                                           "Make sure VoiceStudio is open.")
            return False

    def _speak_kokoro(self, text) -> bool:
        engine = self.engine
        sp = engine.speech
        if not sp.ready() and engine.speech_mod.installed():
            sp.load_async(then=engine.speech_loaded)
            sp.wait_loaded(60)  # it's loading (a few seconds); wait rather than switch voices
        if not sp.ready():
            if not self._lv_warned:
                self._lv_warned = True
                engine.emit("system", "Mirage's own voice isn't installed yet (Settings > Voice), so I'm using the Windows voice."
                            if not engine.speech_mod.installed() else "My voice didn't load, so I'm using the Windows voice. " + sp.detail)
            return False
        try:
            voice, speed, pitch, robot = engine.voice_settings()
            sp.speak(text, voice, speed, pitch, robot, float(engine.cfg.get("voice_volume", 1.0)),
                     stop=self.interrupt.is_set, on_piece=lambda i: engine.emit("speech_progress", (text, i)),
                     keep=self.keeps(text), private=isinstance(text, Private))
            self._lv_warned = False
            return True
        except Exception as e:
            log(f"Mirage's voice failed: {e}")
            sp.last_error = f"{type(e).__name__}: {e}"
            if not self._lv_warned:
                self._lv_warned = True
                engine.emit("system", f"My voice had a problem ({e}), so I'm using the Windows voice for now.")
            return False

    def say(self, text: str, show: bool = True, force: bool = False, private: bool = False):
        """force: speak even when replies are set to subtitles only (for "play a test sentence").
        private: someone else's words (a message you asked to hear): not in the log or the chat history."""
        if not text:
            return
        if isinstance(text, Spoken):  # said already, sentence by sentence, while it was written
            log(f"MIRAGE: {text}")
            self.engine._last_reply = str(text)
            self.engine.emit("reply_end", (self.engine._cmd_n, str(text)))
            return self.end_parts()
        log("MIRAGE: (read something private)" if private else f"MIRAGE: {text}")
        if show:
            if not private and threading.current_thread().name == "mirage-worker":
                self.engine._last_reply = text  # (an alarm that rings meanwhile isn't this command's reply)
            self.engine.emit("reply", text)
        if threading.current_thread().name == "mirage-worker" and self._hushed == self.engine._cmd_n:
            return  # you cut this reply off; don't carry on with the rest of it
        if force or self.engine.cfg.get("speak_replies", True):
            self.speaking.set()
            self.q.put(Private(text) if private else text)
