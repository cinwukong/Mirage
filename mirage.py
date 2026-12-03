"""
MIRAGE engine: puts the parts together and keeps them running.

  settings.py    where things are kept, the log, your settings
  listening.py   the microphone, the wake word, conversations, yes or no
  commands.py    which part answers a command
  voice.py       what Mirage says
  actions.py     what it does on the PC
  skill_env.py   what skills get

Normally started by the app (mirage_app.py). Can also run on its own without a window:  python mirage.py
"""

import json
import queue
import re
import socket
import sys
import threading
import time
from datetime import datetime

import paths
import settings
from actions import Actions
from commands import BUILTIN_GROUPS, Commands, as_said  # noqa: F401 (ui_web and the tests find these here)
from listening import Heard, Listening, list_input_devices  # noqa: F401
from settings import BASE_DIR, DATA_DIR, LOG_PATH, SYSTEM, VERSION, load_config, log, read_version, save_config  # noqa: F401
from skill_env import AppWindow, SkillEnv, skills_url  # noqa: F401
from voice import Voice, beep, voicestudio_check  # noqa: F401

INSTANCE_PORT = 47613


class Engine(Listening, Commands):
    """
    Events sent to listeners as (kind, data):
      status (status, detail) | heard text | reply text | level 0..1 |
      wake | muted bool | show_window | quit
    Status values: loading, listening, awaiting, thinking, speaking, muted, error
    """

    def __init__(self, on_event=None):
        self.cfg = load_config()
        self._listeners = [on_event] if on_event else []
        if settings.config_problem:
            self.emit("system", settings.config_problem)
        self.status, self.status_detail = "loading", ""
        self.mic_muted = False
        self.mic_error = False
        self.error_detail = ""
        self.awaiting_until = 0.0
        self._cmd_n = 0                  # counts commands, so a reply you cut off stays quiet
        self.busy = False                # a command is being carried out
        self._cancel = threading.Event() # you said stop: the command being carried out ends as soon as it can
        self._follow_lock = threading.Lock()
        self._follow_pending = False     # open the follow-up window once Mirage stops talking
        self._await_cap = 0.0
        self._echo_at = 0.0              # when Mirage last heard its own voice through speakers
        self.running = True
        self._restart_audio = threading.Event()
        self.cmd_q: "queue.Queue" = queue.Queue()
        self._wake_cache = (None, None)
        self._taps = []                  # lists collecting what the microphone hears (the microphone test)
        import updater
        updater.TOKEN = (self.cfg.get("github_token") or "").strip()
        import skills
        self.skills = skills
        import memories
        self.memory = memories.Memories(DATA_DIR / "memory.db")
        self._import_old_notes()
        import recall
        import presence
        self.recall = recall
        self.presence = presence
        self.gaming = ""                  # the app running full screen right now, if any
        try:
            self.chats = recall.ChatLog(redact=skills.redact)
        except Exception as e:
            log(f"Chat history unavailable: {e}")
            self.chats = None
        self._last_reply = None
        import speech
        self.speech_mod = speech
        self.speech = speech.Speech(log=log, on_change=lambda: self.emit("speech"))
        self.speech.load_async(then=self.speech_loaded)
        self.voice = Voice(self)
        self.actions = Actions(self)
        import pc
        self.pc = pc
        self._confirming = None          # (event, answer) while Mirage waits for a yes or no
        self.hands = pc.Hands(log=log, confirm=self.confirm, on_start=self._hands_on, on_end=self._hands_off)
        self.nudger = presence.Nudger(self, state_path=recall.HOME / "nudges.json", log=log)
        import brains
        self.brains = {"local": brains.LocalBrain(self), "claude_code": brains.ClaudeCodeBrain(self),
                       "api": brains.ApiBrain(self), "off": brains.OffBrain()}
        import skillkit
        import skillstore
        self._brain_text = ""
        self.skill_store = skillstore.Store(DATA_DIR / "skills", skillstore.https_fetch, skills_url(self.cfg), VERSION)
        self.skillset = skillkit.SkillSet(self.skill_store, SkillEnv(self), off=lambda: set(self.cfg.get("skills_off") or []))
        self.skill_catalog = self._saved_catalog()
        self.skillset.load()

    def _import_old_notes(self):
        """Older versions kept memories and to-dos as markdown notes. Bring them into Mirage's memory, once; the
        notes are left where they are (see memories.old_note_folders for where it looks)."""
        import memories
        try:
            facts, todos = self.memory.import_notes(
                memories.old_note_folders(self.cfg.get("vault_path"), paths.NOTES, BASE_DIR))
        except Exception as e:
            log(f"Couldn't bring in the old notes: {e}")
            return
        if any(k in self.cfg for k in ("vault_path", "daily_log")):  # settings for notes that no longer exist
            for k in ("vault_path", "daily_log"):
                self.cfg.pop(k, None)
            try:
                save_config(self.cfg)
            except Exception as e:
                log(f"Couldn't save settings: {e}")
        if facts or todos:
            log(f"Brought {facts} memories and {todos} to-dos from your old notes into Mirage's memory.")
            self.emit("system", f"I moved what I remember ({facts}) and your to-do list ({todos}) from your notes into "
                                "my own memory. The old notes are still there if you want them.")

    # ---- skills (GLOSSARY.md) ----
    def _saved_catalog(self) -> list:
        """The catalog as last downloaded, so suggestions work offline."""
        try:
            return json.loads((DATA_DIR / "skills" / "catalog.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []

    def update_skills(self):
        """At start: download the catalog and bring installed skills up to date by themselves (each file checked as
        always). Offline, nothing changes."""
        import skillstore
        try:
            catalog = self.refresh_skill_catalog()
        except skillstore.Offline as e:
            log(f"Skill list unavailable: {e}")
            return
        done = []
        for s in catalog:
            if s.get("update"):
                try:
                    self.skill_store.install(s["id"])
                    done.append(f"{s.get('name')} {s.get('version')}")
                except (skillstore.Offline, skillstore.BadSkill) as e:
                    log(f"Couldn't update the skill {s.get('id')}: {e}")
        if done:
            self.skillset.load()
            self.refresh_skill_catalog()
            log("Skills updated: " + ", ".join(done))
            self.emit("system", "I updated " + ", ".join(done) + ".")

    def refresh_skill_catalog(self) -> list:
        """Download the catalog (raises skillstore.Offline) and keep a copy."""
        self.skill_catalog = self.skill_store.catalog()
        try:
            (DATA_DIR / "skills").mkdir(parents=True, exist_ok=True)
            (DATA_DIR / "skills" / "catalog.json").write_text(json.dumps(self.skill_catalog), encoding="utf-8")
        except OSError as e:
            log(f"Couldn't keep the skill list: {e}")
        return self.skill_catalog

    # ---- events / status ----
    @property
    def brain(self):
        return self.brains.get(self.cfg.get("brain", "claude_code"), self.brains["off"])

    def emit(self, kind, data=None):
        for fn in self._listeners:
            try:
                fn(kind, data)
            except Exception as e:
                log(f"listener error: {e}")

    def set_status(self, status, detail=""):
        if status == "error":
            detail = detail or self.error_detail
            self.error_detail = detail
        if (status, detail) != (self.status, self.status_detail):
            self.status, self.status_detail = status, detail
            self.emit("status", (status, detail))

    def idle_status(self):
        if self.mic_error:
            return "error"
        if self.mic_muted:
            return "muted"
        if time.time() < self.awaiting_until:
            return "awaiting"
        return "listening"

    # ---- control from the app ----
    def start(self):
        threading.Thread(target=self.update_skills, daemon=True, name="mirage-skills").start()
        threading.Thread(target=self._audio_loop, daemon=True, name="mirage-audio").start()
        threading.Thread(target=self._worker, daemon=True, name="mirage-worker").start()
        threading.Thread(target=self._learn_loop, daemon=True, name="mirage-learn").start()
        threading.Thread(target=self._presence_loop, daemon=True, name="mirage-presence").start()

    def stop(self):
        self.running = False
        try:
            self.brains["local"].stop()
        except Exception:
            pass
        self._restart_audio.set()
        self.cmd_q.put(None)
        self.voice.q.put(None)

    def submit_text(self, text: str):
        text = text.strip()
        if not text or self._answer(text):
            return
        if self._stops(text.lower().strip(" .,!?")):
            self.emit("heard", text)
            return self.cancel()
        self.cmd_q.put(text)

    # ---- stopping ----
    def cancelled(self) -> bool:
        """You stopped the command being carried out."""
        return self._cancel.is_set()

    def stopped(self) -> bool:
        """No new step may start: you stopped the command, or took the mouse back (Hands)."""
        return self._cancel.is_set() or self.hands.stopped()

    def cancel(self):
        """Stop: what Mirage is thinking, saying and doing on the PC. What it has said already stays said."""
        if self.busy:
            log("Stopped.")
            self._cancel.set()
            self.hands.halt("you said stop")
            for b in self.brains.values():
                try:
                    getattr(b, "cancel", lambda: None)()
                except Exception as e:
                    log(f"The brain didn't stop: {e}")
        self.voice.cut()
        self.emit("interrupted")
        with self._follow_lock:
            self._follow_pending = False
            self.awaiting_until = 0

    # ---- speaking up on its own ----
    def _presence_loop(self):
        """Every few seconds: is something running full screen? Every minute: anything worth speaking up about?"""
        last_tick = time.time()
        while self.running:
            time.sleep(5)
            try:
                game = self.presence.fullscreen_app() if self.cfg.get("quiet_in_games", True) else ""
                if bool(game) != bool(self.gaming):
                    log(f"Full screen: {game}. Staying quiet." if game else "Nothing full screen any more.")
                    self.emit("gaming", game)
                self.gaming = self.nudger.gaming = game
                if time.time() - last_tick >= 60:
                    last_tick = time.time()
                    self.nudger.tick()
            except Exception as e:
                log(f"Presence check failed: {e}")
                time.sleep(30)

    def speak_up(self, text):
        """Mirage says something on its own. Afterwards it listens for a moment, so you can answer."""
        log(f"Speaking up: {text}")
        if self.cfg.get("wake_sound", True):
            beep()
        with self._follow_lock:
            self._follow_pending = self.follow_up_on()
        self.voice.say(text)

    def dnd_text(self):
        """When quiet mode ends, said naturally: "17:30", "tomorrow at 08:00". "" when it's off."""
        until = float(self.cfg.get("dnd_until", 0) or 0)
        if until <= time.time():
            return ""
        return re.sub(r"^(?:today )?at ", "", self.skills.say_time(datetime.fromtimestamp(until)))

    # ---- learning about you ----
    def _learn_loop(self):
        """When a conversation has been quiet for a minute, let Mirage's own brain pick out what it learned."""
        while self.running:
            time.sleep(20)
            try:
                if self._quiet_enough():
                    self.learn_now()
            except Exception as e:
                log(f"Learning from the conversation failed: {e}")
                time.sleep(120)

    def _quiet_enough(self) -> bool:
        if not (self.chats and self.cfg.get("auto_learn", True) and self.cfg.get("brain") == "local"):
            return False
        lb = self.brains["local"]
        if not (lb.available() and lb.llm.running() and lb.llm.key == lb.key()):
            return False  # never wake the brain (and take graphics memory) just to learn
        busy = self.status not in ("listening", "muted") or not self.cmd_q.empty() or self.voice.speaking.is_set() \
            or self.hands.active or self._confirming
        return not busy and time.time() - self.chats.last_time() >= 60

    def learn_now(self) -> list:
        rows = self.chats.pending(24)
        if not rows:
            return []
        talk = [r for r in rows if len(r["you"].split()) >= 4]  # "pause", "next song" teach nothing
        saved = []
        if talk:
            convo = "\n".join(f"User: {r['you']}" + (f"\nMirage: {r['mirage'][:300]}" if r["mirage"] else "") for r in talk)
            known = [f"[{f['topic'] or 'Me'}] {f['text']}" for f in self.memory.facts()]
            facts = self.recall.ask_for_facts(self.brains["local"].llm, convo, known)
            saved = self.recall.save_facts(self.memory, facts, log, self.skills.SENSITIVE_FACT)
            log(f"Learning: read {len(talk)} exchange{'s' if len(talk) != 1 else ''}; the brain suggested "
                f"{len(facts)} fact{'s' if len(facts) != 1 else ''}, {len(saved)} new.")
            if saved:
                self.emit("memory_changed")
        self.chats.mark_learned([r["id"] for r in rows])
        return saved

    def _hands_on(self):
        self.set_status("acting", "Using your PC. Press Esc to stop.")
        self.emit("glow", True)

    def _hands_off(self):
        self.emit("glow", False)
        if self.status == "acting":
            self.set_status("thinking")

    def glow_briefly(self, seconds=2.5):
        """The purple edge glow while Mirage looks at the screen (Screen control). Overlapping looks keep it on until
        the last one is over."""
        self._glow_until = max(getattr(self, "_glow_until", 0.0), time.time() + seconds)
        self.emit("glow", True)

        def maybe_off():
            if time.time() >= self._glow_until - 0.05:
                self.emit("glow", bool(self.hands.active))
        threading.Timer(seconds, maybe_off).start()

    def set_muted(self, muted: bool):
        self.mic_muted = bool(muted)
        self.awaiting_until = 0
        log("Microphone muted." if muted else "Microphone on.")
        self.emit("muted", self.mic_muted)
        if not self.voice.speaking.is_set():
            self.set_status(self.idle_status())

    def update_config(self, changes: dict):
        old = dict(self.cfg)
        self.cfg.update(changes)
        try:
            save_config(self.cfg)
        except Exception as e:
            log(f"Couldn't save settings: {e}")
        if "input_device" in changes and changes["input_device"] != old.get("input_device"):
            self._restart_audio.set()
        if "anthropic_api_key" in changes or "anthropic_model" in changes:
            self.brains["api"].reload()
        if "claude_model" in changes or "claude_power" in changes:
            threading.Thread(target=self.brains["claude_code"].reset, daemon=True).start()
        if changes.get("local_model", old.get("local_model")) != old.get("local_model") or (
                "brain" in changes and changes["brain"] != "local" and old.get("brain") == "local") or (
                "brain_idle_minutes" in changes and changes["brain_idle_minutes"] != old.get("brain_idle_minutes")):
            threading.Thread(target=self.brains["local"].stop, daemon=True).start()  # restarts on the next question
        if self.cfg.get("voice_engine") == "mirage" and any(
                k in changes and changes[k] != old.get(k) for k in ("kokoro_voice", "voice_rate", "voice_pitch", "voice_robot", "voice_engine")):
            self.warm_voice()
        if "github_token" in changes:
            import updater
            updater.TOKEN = (changes["github_token"] or "").strip()
        self.emit("config", sorted(changes))  # e.g. quiet mode said out loud: the app's Quiet button follows

    COMMON_LINES = ["Mirage online.", "Yes?", "Done.", "Playing.", "Paused.", "Got it. I'll remember that.",
                    "Hello. This is how I sound.", "It's already playing.", "It's already paused.", "Here I am.",
                    "How long should the timer be?", "Something went wrong.", "Opening it."]

    def voice_settings(self):
        c = self.cfg
        return (c.get("kokoro_voice") or self.speech_mod.DEFAULT_VOICE,
                max(0.5, min(2.0, int(c.get("voice_rate", 185)) / 185)),
                int(c.get("voice_pitch", 0) or 0), int(c.get("voice_robot", 0) or 0))

    def warm_voice(self):
        """Prepare the lines Mirage says most with the current voice settings, so they play instantly."""
        if self.speech.ready() and self.cfg.get("voice_engine") == "mirage":
            self.speech.warm_up(*self.voice_settings(), self.COMMON_LINES)

    def speech_loaded(self):
        """Mirage's own voice and ears are ready: switch the microphone over to them and tidy up."""
        if self.cfg.get("voice_engine") == "windows" and not self.cfg.get("_speech_switched"):
            self.update_config({"voice_engine": "mirage", "_speech_switched": True})  # first time: use the new voice
        self.warm_voice()
        if getattr(self, "_on_vosk", False):
            self._restart_audio.set()  # hear with Parakeet from now on
        threading.Thread(target=self.speech_mod.remove_old_engines, args=(log,), daemon=True).start()
        self.emit("speech")

    # ---- background threads ----
    def _worker(self):
        while self.running:
            item = self.cmd_q.get()
            if item is None:
                break
            self._cmd_n += 1
            self._cancel.clear()
            self.busy = True
            self._follow_pending = False
            self.set_status("thinking")
            text = item
            self._last_reply = None
            try:
                self.handle(text)
                if self.chats and self.cfg.get("chat_history", True):
                    self.chats.add(text, self._last_reply or "", learned=self.cancelled())  # (half an answer teaches nothing)
            except Exception as e:
                log(f"Error handling '{text}': {e}")
                self.voice.say("Something went wrong.")
            finally:
                self.busy = False
            with self._follow_lock:
                carry_on = isinstance(item, Heard) and self.follow_up_on() and self.running and self.cmd_q.empty() \
                    and not self.cancelled()
                self._cancel.clear()  # it only counts for the command it stopped
                if carry_on and self.voice.speaking.is_set():
                    self._follow_pending = True  # opens when the reply has been said
                    continue
                if carry_on:
                    self.open_follow_up()
                    continue
            if not self.voice.speaking.is_set():
                self.set_status(self.idle_status())


# --------------------------------------------------------------------------- #
# Single instance: a second launch asks the running one to show its window
# --------------------------------------------------------------------------- #
def acquire_instance(on_show=None):
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        s.bind(("127.0.0.1", INSTANCE_PORT))
        s.listen(4)
    except OSError:
        try:
            c = socket.create_connection(("127.0.0.1", INSTANCE_PORT), timeout=1)
            c.sendall(b"show")
            c.close()
        except Exception:
            pass
        return None

    def accept_loop():
        while True:
            try:
                conn, _ = s.accept()
                data = conn.recv(16)
                conn.close()
            except OSError:
                break
            if data == b"show" and on_show:
                on_show()

    threading.Thread(target=accept_loop, daemon=True).start()
    return s


if __name__ == "__main__":
    if not acquire_instance():
        log("Mirage is already running.")
        sys.exit(0)
    engine = Engine()
    engine.start()
    try:
        while engine.running:
            time.sleep(0.5)
    except KeyboardInterrupt:
        engine.stop()
    log("Mirage stopped.")
