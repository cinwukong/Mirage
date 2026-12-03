"""
Hearing you: the microphones, the wake word, carrying on a conversation without it, talking over Mirage, and waiting for a
yes or no. Listening is a part of the Engine (mirage.py), in a file of its own.
"""

import json
import queue
import random
import re
import threading
import time
import zipfile
from array import array

from settings import DATA_DIR, log
from voice import beep


MODEL_DIR = DATA_DIR / "model"
MODEL_URL = "https://alphacephei.com/vosk/models/vosk-model-small-en-us-0.15.zip"
MODEL_SIZE, MODEL_SHA256 = 41205931, "30f26242c4eb449f948e42cb302dd7a686cb29a3423a8367f99ff41780942498"
SAMPLE_RATE = 16000
MIC_SILENCE = 5.0  # seconds without any sound data (a quiet room still sends some): the microphone is gone


def _default_hostapi():
    import sounddevice as sd
    try:
        return sd.query_devices(kind="input")["hostapi"]
    except Exception:
        return None


def list_input_devices() -> list:
    """Names of available microphones (one entry per device)."""
    try:
        import sounddevice as sd
        api = _default_hostapi()
        names = []
        for d in sd.query_devices():
            if d["max_input_channels"] > 0 and (api is None or d["hostapi"] == api):
                if d["name"] not in names:
                    names.append(d["name"])
        return names
    except Exception as e:
        log(f"Couldn't list microphones: {e}")
        return []


def resolve_input_device(name):
    if not name:
        return None
    import sounddevice as sd
    api = _default_hostapi()
    for i, d in enumerate(sd.query_devices()):
        if d["max_input_channels"] > 0 and d["name"] == name and (api is None or d["hostapi"] == api):
            return i
    log(f"Microphone '{name}' not found, using the default one.")
    return None


def ensure_model(progress=lambda msg: None):
    """The basic recognizer's model, in the data folder: downloaded once, and checked like every other download."""
    if MODEL_DIR.exists() and any(MODEL_DIR.iterdir()):
        return
    import shutil
    import download
    zip_path, new = DATA_DIR / "model.zip", DATA_DIR / "model.new"
    progress("Downloading speech model (one time, about 40 MB)…")
    log("Downloading speech model...")
    download.fetch(MODEL_URL, zip_path, progress, "the basic hearing", MODEL_SIZE, MODEL_SHA256)
    progress("Unpacking speech model…")
    shutil.rmtree(new, ignore_errors=True)  # left over from a try that failed
    with zipfile.ZipFile(zip_path) as z:
        top = z.namelist()[0].split("/")[0]
        z.extractall(new)
    if MODEL_DIR.exists():
        MODEL_DIR.rmdir()  # empty (checked above)
    (new / top).rename(MODEL_DIR)
    shutil.rmtree(new, ignore_errors=True)
    zip_path.unlink()
    log("Speech model ready.")


# --------------------------------------------------------------------------- #
# Speech output
# --------------------------------------------------------------------------- #
class Heard(str):
    """A command you said out loud (typed ones are plain strings): after the reply, Mirage keeps listening."""


# Said while Mirage is waiting for you to carry on: these end the conversation instead of being commands.
FOLLOW_UP_END = re.compile(r"(?:no|nope|nah|nothing|no thanks?|no thank you|never ?mind|that'?s (?:all|it|everything)|"
                           r"i'?m (?:good|done|fine)|all good|stop(?: it| talking| that)?|cancel|shut up|be quiet|quiet|enough|okay stop|"
                           r"(?:good ?)?bye(?: bye)?|see you|later|that'?ll be all)(?: (?:thanks|thank you|mirage))*")
# said (or typed) while Mirage thinks or talks: it stops
STOP = re.compile(r"(?:stop(?: it| that| talking| thinking| now)?|cancel(?: that| it)?|never ?mind|be quiet|quiet|shut up|"
                  r"enough|forget it|hush|silence)(?: (?:please|mirage|now|thanks))*")
FOLLOW_UP_THANKS = re.compile(r"(?:(?:okay|ok|great|cool|perfect|nice|awesome) )?(?:thanks|thank you|cheers)(?: (?:so much|a lot|mirage))*")
FOLLOW_UP_OK = re.compile(r"(?:okay|ok|alright|all right|cool|great|perfect|nice|awesome|got it|good|sure|right)(?: (?:then|thanks|mirage))*")
FOLLOW_UP_WAIT = re.compile(r"(?:wait|hold on|hang on|one (?:sec|second)|just a (?:sec|second))(?: a (?:sec|second))?")
FILLERS = {"uh", "um", "umm", "uhh", "hmm", "hm", "mm", "mhm", "ah", "oh", "huh", "er", "erm"}


def _letters(t: str) -> str:
    return re.sub(r"[^a-z0-9]", "", t.lower())


def _echo_letters(heard: str, said: str) -> int:
    """How many letters of what was heard are runs of what Mirage was saying."""
    from difflib import SequenceMatcher
    h, s = _letters(heard), _letters(said)
    if not h or not s:
        return 0
    run = min(3, len(h)) if len(h) <= 5 else 4  # shorter matches are just chance
    return sum(b.size for b in SequenceMatcher(None, h, s, autojunk=False).get_matching_blocks() if b.size >= run)


def echo_score(heard: str, said: str) -> float:
    """How much of what was heard is Mirage's own voice (1.0: all of it). Works on letters, so
    "the wether today" still matches "the weather today", and "1754" matches "17:54"."""
    n = len(_letters(heard))
    return _echo_letters(heard, said) / n if n else 0.0


def strip_echo(heard: str, said: str) -> str:
    """Take Mirage's own voice off the start and end of what was heard (through speakers you get both at once)."""
    words, least = heard.split(), min(6, len(_letters(said)))

    def gain(part):  # letters that are Mirage's, minus a penalty for letters that aren't
        got = _echo_letters(part, said)
        return got - 2 * (len(_letters(part)) - got)

    best, cut = 0, 0
    for k in range(1, len(words)):  # the start that's Mirage talking
        start = " ".join(words[:k])
        g = gain(start)
        if g > best and len(_letters(start)) >= least and echo_score(start, said) >= 0.75:
            best, cut = g, k
    words = words[cut:]
    best, cut = 0, len(words)
    for k in range(1, len(words) - 2):  # the end (3 words or more, so your own words survive)
        end = " ".join(words[k:])
        g = gain(end)
        if g > best and echo_score(end, said) >= 0.75:
            best, cut = g, k
    return " ".join(words[:cut])


def word_list(text: str) -> list:
    return re.findall(r"[a-z0-9]+(?:'[a-z]+)?", (text or "").lower().replace("’", "'"))


class Listening:
    def follow_up_on(self):
        return bool(self.cfg.get("follow_up", True)) and not self.mic_muted

    def open_follow_up(self, seconds=None):
        """Listen for the next thing you say, without needing the wake word."""
        secs = float(seconds or self.cfg.get("follow_up_seconds", 8) or 8)
        self.awaiting_until = max(self.awaiting_until, time.time() + secs)
        self._await_cap = self.awaiting_until + 20  # talking keeps it open, but not forever
        self.set_status("awaiting")

    def end_follow_up(self):
        with self._follow_lock:
            self._follow_pending = False
            self.awaiting_until = 0
        if not self.voice.speaking.is_set():
            self.set_status(self.idle_status())

    def done_speaking(self):
        """The voice has finished everything it had to say."""
        with self._follow_lock:
            if self._follow_pending and self.cmd_q.empty():
                self._follow_pending = False
                self.open_follow_up()
                return
        self.set_status(self.idle_status())

    # ---- yes or no before something that can't be undone ----
    _YES = (r"(?:yes|yeah|yep|yup|sure|ok|okay|do it|do that|go ahead|go for it|send it|please do|confirm|correct|"
            r"affirmative|absolutely|definitely|of course|that'?s right)")
    YES = re.compile(_YES + r"(?:[ ,.!]+(?:" + _YES + r"|please|now|thanks|thank you|mirage))*")  # the whole answer

    def confirm(self, question: str, timeout=20.0) -> bool:
        """Ask out loud and wait for "yes" (said or typed). Anything else, Esc, or silence is a no."""
        said = self.ask_user(question, timeout)
        yes = said is not None and self._is_yes(said)
        log(f"Asked {question!r}: {'yes' if yes else 'no'} ({said!r})")
        return yes

    def _is_yes(self, text) -> bool:
        c = re.sub(r"^(?:mirage[, ]+)", "", text.lower().strip(" .,!"))
        return bool(self.YES.fullmatch(c))  # "ok hold on" and "yes?" aren't a yes

    def ask_user(self, question: str, timeout=25.0):
        """Ask something out loud and wait for the answer, said or typed. None if nothing comes."""
        if self.cancelled():
            return None  # you stopped it: nothing more is asked
        ev, answer = threading.Event(), {}
        self._confirming = (ev, answer)
        try:
            self.voice._hushed = -1  # always ask, even if you cut Mirage off earlier
            self.voice.say(question)
            end = time.time() + 15
            while self.voice.sounding() and time.time() < end and not ev.is_set():
                time.sleep(0.05)
            self.open_follow_up(timeout)
            end = time.time() + timeout + 3
            while not ev.is_set() and time.time() < end and not self.stopped():
                ev.wait(0.1)
            return answer.get("said")
        finally:
            self._confirming = None
            with self._follow_lock:
                self.awaiting_until = 0
            if self.hands.active:
                self.set_status("acting", "Using your PC. Press Esc to stop.")

    def _answer(self, text) -> bool:
        """If Mirage is waiting for a yes or no, this is it."""
        pending = self._confirming
        if not pending:
            return False
        ev, answer = pending
        self.emit("heard", text)  # shown in the conversation like anything else you say
        answer["said"] = text
        ev.set()
        return True

    @property
    def wake_re(self):
        words = tuple(w.lower().strip() for w in self.cfg.get("wake_words", []) if w.strip()) or ("mirage",)
        if self._wake_cache[0] != words:
            pattern = r"\b(" + "|".join(re.escape(w) for w in sorted(words, key=len, reverse=True)) + r")\b"
            self._wake_cache = (words, re.compile(pattern))
        return self._wake_cache[1]

    def _audio_loop(self):
        self.set_status("loading", "Preparing speech recognition…")
        if self.speech_mod.installed():
            self.speech.wait_loaded(90)
        model = None
        first = True
        while self.running:
            self._restart_audio.clear()
            audio_q: "queue.Queue" = queue.Queue()
            parakeet = self.speech.ready()
            if not parakeet and model is None:
                try:  # the basic recognizer, until Mirage's own ears are installed
                    ensure_model(lambda msg: self.set_status("loading", msg))
                    from vosk import Model, KaldiRecognizer, SetLogLevel
                    SetLogLevel(-1)
                    model = Model(str(MODEL_DIR))
                except Exception as e:
                    log(f"Speech recognition failed to load: {e}")
                    self.mic_error = True
                    self.set_status("error", f"Speech recognition failed to load: {e}")
                    self._restart_audio.wait(30)
                    continue
            self._on_vosk = not parakeet

            def callback(indata, frames, t, status):
                audio_q.put((time.time(), bytes(indata)))

            try:
                import sounddevice as sd
                device = resolve_input_device(self.cfg.get("input_device"))
                rec = None
                if not parakeet:
                    from vosk import KaldiRecognizer
                    rec = KaldiRecognizer(model, SAMPLE_RATE)
                with sd.RawInputStream(samplerate=SAMPLE_RATE, blocksize=2000, dtype="int16",
                                       channels=1, device=device, callback=callback):
                    self.mic_error = False
                    self.set_status(self.idle_status())
                    log(f"Listening on: {self.cfg.get('input_device') or 'default microphone'}"
                        f" ({'Parakeet' if parakeet else 'basic recognizer'})")
                    if first:
                        first = False
                        self.voice.say("Mirage online.")
                    if parakeet:
                        self._listen_parakeet(audio_q)
                    else:
                        self._listen(rec, audio_q)
            except Exception as e:
                log(f"Microphone error: {e}")
                self.mic_error = True
                self.set_status("error", f"Microphone problem: {e}")
                self._restart_audio.wait(5)

    @staticmethod
    def _mic_alive(got_at):
        """Raises when the microphone sends nothing any more (unplugged): the audio loop then opens it again."""
        if time.time() - got_at > MIC_SILENCE:
            raise RuntimeError("the microphone stopped sending sound")

    def _feed_taps(self, samples):
        for tap in list(self._taps):
            tap.extend(samples)

    def record(self, seconds: float) -> list:
        """What the microphone hears for a few seconds (16 kHz, -1..1), through the stream Mirage already listens
        on. Empty if the microphone is muted or not working."""
        tap = []
        self._taps.append(tap)
        try:
            time.sleep(seconds)
        finally:
            self._taps.remove(tap)
        return tap

    def barge_in_on(self):
        return bool(self.cfg.get("barge_in", True)) and self.cfg.get("voice_engine") == "mirage" and self.speech.ready()

    def _listen_parakeet(self, audio_q):
        """Cut the mic into pieces of speech; a separate thread writes each down and looks for the wake word.
        With barge-in on it keeps listening while Mirage talks, so you can talk over it to cut it off."""
        import numpy as np
        listener = self.speech_mod.Listener(self.speech)
        echo = self.speech_mod.EchoMeter(self.speech)
        pieces: "queue.Queue" = queue.Queue()
        stop = threading.Event()
        threading.Thread(target=self._ears, args=(pieces, stop), daemon=True, name="mirage-ears").start()
        talk_from, next_check, over = None, 0.0, False
        got_at = time.time()
        try:
            while self.running and not self._restart_audio.is_set():
                try:
                    got_at, data = audio_q.get(timeout=0.5)
                except queue.Empty:
                    self._mic_alive(got_at)
                    continue
                if self.mic_muted:
                    self.emit("level", 0.0)
                    listener.reset()
                    continue
                x = np.frombuffer(data, dtype="<i2").astype(np.float32) / 32768
                self._feed_taps(x)
                self.emit("level", float(np.max(np.abs(x))) if len(x) else 0.0)
                if echo.hears_voice(x, got_at):
                    self._heard_myself(f"the mic carries my voice, {echo.score:.0f}")
                elif echo.clear >= 6 and self.speakers():
                    self._echo_at = 0.0  # 3 s of talking without hearing itself: a headset again
                    log("Mirage can't hear itself any more (headset?), so talking over it cuts it off again.")
                talking = self.voice.sounding()
                if talking and not self.barge_in_on():
                    listener.reset()  # don't listen to ourselves
                    talk_from, over = None, False
                    continue
                now = time.time()
                if not talking and self.status == "awaiting" and now > self.awaiting_until:
                    self.set_status(self.idle_status())
                out = listener.feed(x)
                you = listener.speaking()
                if you and talking:
                    over = True
                    talk_from = talk_from or now
                    if now - talk_from >= 0.25 and now >= next_check and not self.voice.interrupt.is_set():
                        next_check = now + 0.7  # check it's you and not Mirage's own voice, then stop talking
                        clip = listener.recent(min(3.0, now - talk_from + 0.5))
                        threading.Thread(target=self._check_barge_in, args=(clip,), daemon=True).start()
                elif not you:
                    talk_from = None
                if you and not talking and self.awaiting_until and now < self.awaiting_until + 0.3:
                    self.awaiting_until = min(max(self.awaiting_until, now + 1.2), self._await_cap)  # still talking
                for piece in out:  # over: started while Mirage talked; echo: may have Mirage's voice in it
                    pieces.put((piece, now, over, over or talking or now - self.voice.last_end < 0.8))
                if out and not you:
                    over = False
        finally:
            stop.set()
            pieces.put(None)

    def _heard_myself(self, why):
        """The mic picks up Mirage's voice: you're on speakers (a headset mic doesn't)."""
        if not self.speakers():
            log(f"Mirage can hear itself through the speakers ({why}), so only its name cuts it off now.")
        self._echo_at = time.time()

    def speakers(self) -> bool:
        """Mirage has heard its own voice lately: you're on speakers, not a headset. Then only its name cuts it off."""
        return time.time() - self._echo_at < 900

    def _clean(self, heard, over=False) -> str:
        """What you said to Mirage, or "" for a cough, an "um", or Mirage's own voice coming back through speakers.
        over: it was heard while Mirage was talking."""
        said = self.voice.recent_text() if over and heard else ""
        if said:
            score = echo_score(heard, said)
            if score >= 0.75 and len(_letters(heard)) >= 8:
                self._heard_myself(f"heard my own words: {self.voice.quote(heard)}")
            if score >= 0.75 or self.speakers():
                heard = strip_echo(heard, said)  # keep what you said in between
                if echo_score(heard, said) >= 0.75:
                    return ""
        words = word_list(heard)
        if not words or all(w in FILLERS for w in words):
            return ""
        return heard

    def _cuts_in(self, heard) -> bool:
        """Should this (heard while Mirage talks) cut it off? With a headset anything you say does."""
        return not self.speakers() or self.speech_mod.strip_wake(heard, self.cfg.get("wake_words", []))[0]

    def _check_barge_in(self, clip):
        if not self.voice.speaking.is_set() or self.voice.interrupt.is_set():
            return
        try:
            heard = self._clean(self.speech.transcribe(clip), over=True)
        except Exception:
            return
        if heard and self._cuts_in(heard):
            log(f"Talked over by: {self.voice.quote(heard)}")
            self._barge_in()

    def _barge_in(self):
        """You talked over Mirage: stop talking and treat what you're saying as the next command."""
        if self.voice.speaking.is_set() and not self.voice.interrupt.is_set():
            if self._confirming:  # you answered before the question was over: only the question is cut off
                self.voice.cut()
                self.emit("interrupted")
            else:
                self.cancel()  # also the rest the brain is still writing
        self.open_follow_up(4)

    def _stops(self, c) -> bool:
        """These words, now, mean Mirage should stop what it's doing (a skill's question gets them as its answer)."""
        return bool(STOP.fullmatch(c)) and not self.skillset.waiting() and (self.busy or self.voice.speaking.is_set())

    def _take(self, command, follow):
        """A command heard from you. follow: said without the wake word, while Mirage was waiting for you."""
        if self._answer(command):
            return
        c = command.lower().strip(" .,!?")
        if self._stops(c):
            self.emit("heard", command)
            return self.cancel()
        if self.hands.active and (FOLLOW_UP_END.fullmatch(c) or FOLLOW_UP_WAIT.fullmatch(c)):
            self.hands.halt("you said stop")  # it's using the PC: stop that now
            return self.end_follow_up()
        if self.skillset.waiting():  # a skill asked something: this is the answer, also "no" and "never mind"
            with self._follow_lock:
                self._follow_pending = False
                self.awaiting_until = 0
            ends = FOLLOW_UP_END.fullmatch(c) or FOLLOW_UP_THANKS.fullmatch(c)
            self.cmd_q.put(command if ends else Heard(command))
            return
        if follow:
            if FOLLOW_UP_WAIT.fullmatch(c):
                return self.open_follow_up(12)
            if FOLLOW_UP_THANKS.fullmatch(c):
                self.end_follow_up()
                return self.voice.say(random.choice(["Anytime.", "You're welcome.", "Any time."]))
            asked = (self._last_reply or "").rstrip().endswith("?")
            if FOLLOW_UP_END.fullmatch(c) or (FOLLOW_UP_OK.fullmatch(c) and not asked):
                log(f"Conversation ended: {command!r}")
                return self.end_follow_up()
        with self._follow_lock:
            self._follow_pending = False
            self.awaiting_until = 0
        ends = FOLLOW_UP_END.fullmatch(c) or FOLLOW_UP_THANKS.fullmatch(c)
        self.cmd_q.put(command if ends else Heard(command))  # "Mirage, stop" doesn't keep the conversation going

    def _ears(self, pieces, stop):
        timeout = lambda: float(self.cfg.get("command_timeout_seconds", 6))
        while not stop.is_set():
            item = pieces.get()
            if item is None:
                break
            piece, cut_at, over, echo = item
            try:
                heard = self.speech.transcribe(piece)
            except Exception as e:
                log(f"Hearing failed: {e}")
                continue
            if not heard:
                continue
            raw, heard = heard, self._clean(heard, echo)
            if not heard:
                if echo and word_list(raw):
                    log(f"(that was my own voice: {self.voice.quote(raw)})")
                continue
            found, command = self.speech_mod.strip_wake(heard, self.cfg.get("wake_words", []))
            if over and not found and self.speakers():
                log(f"(said over me without my name, on speakers: {self.voice.quote(heard)})")
                continue  # through speakers that's usually a mix of you and me; only "Mirage, …" counts
            barged = echo and self.barge_in_on() and self._cuts_in(heard)
            if barged:
                self._barge_in()
            if found:
                log(f"Heard: {heard!r}")
                if command:
                    self._take(command, follow=False)
                else:
                    self.emit("wake")
                    if self.cfg.get("wake_sound", True):
                        beep()
                    self.open_follow_up(timeout() + 2)
                    self.voice.say("Yes?", show=False)
            elif command and (barged or cut_at <= self.awaiting_until + 0.3):
                log(f"Heard: {heard!r}")
                self._take(command, follow=True)

    def _listen(self, rec, audio_q):
        timeout = lambda: float(self.cfg.get("command_timeout_seconds", 6))
        utter = bytearray()
        got_at = time.time()
        while self.running and not self._restart_audio.is_set():
            try:
                got_at, data = audio_q.get(timeout=0.5)
            except queue.Empty:
                Listening._mic_alive(got_at)
                continue
            if self.mic_muted:
                self.emit("level", 0.0)
                rec.Reset()
                continue
            samples = array("h", data)
            if self._taps:
                self._feed_taps([s / 32768 for s in samples])
            self.emit("level", (max(max(samples), -min(samples)) / 32768) if samples else 0.0)
            if self.voice.sounding():
                rec.Reset()  # don't listen to ourselves
                utter.clear()
                continue
            if self.status == "awaiting" and time.time() > self.awaiting_until:
                self.set_status(self.idle_status())
            utter.extend(data)
            if len(utter) > SAMPLE_RATE * 2 * 25:  # keep at most ~25 s of one utterance
                del utter[:len(utter) - SAMPLE_RATE * 2 * 25]
            if not rec.AcceptWaveform(data):
                continue
            pcm = bytes(utter)
            utter.clear()
            text = json.loads(rec.Result()).get("text", "").strip()
            if not text:
                continue

            m = self.wake_re.search(text)
            if m:
                command = text[m.end():].strip()
                if command:
                    self._take(command, follow=False)
                else:
                    self.emit("wake")
                    if self.cfg.get("wake_sound", True):
                        beep()
                    self.open_follow_up(timeout() + 2)
                    self.voice.say("Yes?", show=False)
            elif time.time() < self.awaiting_until:
                self._take(text, follow=True)
