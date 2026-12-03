"""
MIRAGE engine - the listening / speaking / command brain.

Normally started by the app (mirage_app.py). Can also run on its own without a
window:  python mirage.py

Say "mirage" followed by a command, e.g. "mirage open youtube", or just
"mirage", wait for "Yes?", then say the command.
"""

import collections
import json
import os
import platform
import queue
import random
import re
import socket
import subprocess
import sys
import threading
import time
import urllib.parse
import webbrowser
import zipfile
from array import array
from datetime import datetime
from pathlib import Path

import paths
import settings
import shortcuts
# ---- moved to their own files; the old names keep working ----
from listening import (FILLERS, FOLLOW_UP_END, FOLLOW_UP_OK, FOLLOW_UP_THANKS, FOLLOW_UP_WAIT, Heard, Listening,
    MIC_SILENCE, MODEL_DIR, MODEL_SHA256, MODEL_SIZE, MODEL_URL, SAMPLE_RATE, _default_hostapi,
    _echo_letters, _letters, echo_score, ensure_model, list_input_devices, resolve_input_device,
    strip_echo, word_list)  # noqa: F401
from skill_env import (AppWindow, SkillEnv, skills_url)  # noqa: F401
from actions import (Actions, NUM_WORDS, parse_duration)  # noqa: F401
from voice import (Private, VOICESTUDIO_PRESETS, Voice, _http, beep, voicestudio_check, voicestudio_speech,
    wav_with_volume)  # noqa: F401
from settings import (BASE_DIR, CONFIG_PATH, DATA_DIR, DEFAULT_CONFIG, LOG_PATH, NEW_INSTALL, READ_TRIES, SYSTEM, VERSION,
    _put_aside, _rescue_settings, _save_config, load_config, log, migrate_from_app_folder, read_settings,
    read_version, save_config)  # noqa: F401
INSTANCE_PORT = 47613


def as_said(original: str, m, group=1) -> str:
    """The words a pattern found in the lower-case text, with the capitals you used."""
    a, b = m.span(group)
    return original[a:b] if original[a:b].lower() == m.group(group) else m.group(group)


# --------------------------------------------------------------------------- #
# The engine
# --------------------------------------------------------------------------- #
OPEN_WORDS = re.compile(r"^(?:open|launch|start|go to) (.+)$")  # "open discord": your names, then skills, then sites


class Engine(Listening):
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
        if text and not self._answer(text):
            self.cmd_q.put(text)

    def forget(self, words) -> str:
        """"Forget about my cat": the memories with those words. Several are read out and asked about first."""
        hits = self.memory.matching(words)
        if not hits:
            return "I couldn't find that in my memory."
        if len(hits) > 1:
            some = "; ".join(self.skills.spoken_fact(f["text"]).rstrip(".") for f in hits[:3])
            more = f"; and {len(hits) - 3} more" if len(hits) > 3 else ""
            if not self.confirm(f"That's {len(hits)} things I remember: {some}{more}. Should I forget them all?"):
                return "Okay, I kept them."
        for f in hits:
            self.memory.delete_fact(f["id"])
        self.unlearn(hits)
        return "Forgotten."

    def unlearn(self, facts):
        """The learner reads recent chats: the ones these forgotten facts came from are left out, or it would find them
        again and save them."""
        if not self.chats:
            return
        import memories
        wanted = [memories._keys(f["text"], drop_short=False) for f in facts]
        ids = []
        for r in self.chats.pending(500):
            said = memories._keys(f"{r['you']} {r['mirage']}", drop_short=False)
            if any(k and len(k & said) >= 0.6 * len(k) for k in wanted):
                ids.append(r["id"])
        self.chats.mark_learned(ids)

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

    def interview(self):
        """"Get to know me": a few questions, the answers saved to memory."""
        rc = self.recall
        known = " ".join(f["text"] for f in self.memory.me_facts(80)).lower()
        lb = self.brains["local"]
        use_brain = self.cfg.get("brain") == "local" and lb.available()
        if use_brain:
            ok, why = lb._ensure_running()
            use_brain = ok
        self.voice.say("Okay, a few quick questions so I know you better. Say skip to skip one, or stop when you've had enough.")
        saved, asked = 0, 0
        for key, question, known_re in rc.INTERVIEW:
            if key != "style" and re.search(known_re, known) and asked < 5:
                continue  # I already know this
            said = self.ask_user(question, 30)
            asked += 1
            if said is None:
                self.voice.say("I'll stop there.")
                break
            low = re.sub(r"^(?:mirage[, ]+)", "", said.lower().strip(" .,!?"))
            if rc.INTERVIEW_STOP.fullmatch(low):
                break
            if rc.INTERVIEW_SKIP.fullmatch(low):
                continue
            facts = []
            if use_brain:
                try:
                    known_list = [f"[{f['topic'] or 'Me'}] {f['text']}" for f in self.memory.facts()]
                    facts = rc.ask_for_facts(lb.llm, f"Mirage: {question}\nUser: {said}", known_list)
                except Exception as e:
                    log(f"Interview: the brain couldn't sort that answer: {e}")
            if not facts:
                facts = [{"topic": "Me", "fact": f"Asked \"{question}\", the user said: {said}", "replaces": ""}]
            saved += len(rc.save_facts(self.memory, facts, log, self.skills.SENSITIVE_FACT, noticed=False))
            self.set_status("thinking")
        self.emit("memory_changed")
        return (f"Thanks. I saved {saved} thing{'s' if saved != 1 else ''} about you. You can see them on the Memory page."
                if saved else "Okay. Ask me again any time.")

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
            self._follow_pending = False
            self.set_status("thinking")
            text = item
            self._last_reply = None
            try:
                self.handle(text)
                if self.chats and self.cfg.get("chat_history", True):
                    self.chats.add(text, self._last_reply or "")
            except Exception as e:
                log(f"Error handling '{text}': {e}")
                self.voice.say("Something went wrong.")
            with self._follow_lock:
                carry_on = isinstance(item, Heard) and self.follow_up_on() and self.running and self.cmd_q.empty()
                if carry_on and self.voice.speaking.is_set():
                    self._follow_pending = True  # opens when the reply has been said
                    continue
                if carry_on:
                    self.open_follow_up()
                    continue
            if not self.voice.speaking.is_set():
                self.set_status(self.idle_status())

    def run_voice_command(self, cmd):
        """Run one of the user's own shortcuts. Returns what to say."""
        action, target = cmd.get("action", "open"), (cmd.get("target") or "").strip()
        a = self.actions
        if action == "say":
            return target
        if action == "type":
            return a.type_text(target)
        if action == "keys":
            try:
                import pyautogui
                keys = [k.strip().lower() for k in re.split(r"[+ ]+", target) if k.strip()]
                pyautogui.hotkey(*keys) if len(keys) > 1 else pyautogui.press(keys[0])
                return ""
            except Exception as e:
                return f"I couldn't press those keys: {e}"
        if action == "run":
            try:
                subprocess.Popen(target, shell=True, cwd=str(Path.home()))
                return "Done."
            except Exception as e:
                return f"That didn't run: {e}"
        # open: website, app, file, folder or link
        if re.match(r"^https?://", target) or re.match(r"^[\w.-]+\.[a-z]{2,}(/|$)", target):
            webbrowser.open(target if target.startswith("http") else "https://" + target)
            return "Opening it."
        try:
            if SYSTEM == "Windows":
                import apps
                apps.start(target)  # your own shortcut: a program, file, folder or link, started as you entered it
            else:
                subprocess.Popen(["xdg-open", target])
            return "Opening it."
        except Exception as e:
            return f"I couldn't open that: {e}"

    # ---- command router ----
    def handle(self, text: str):
        original = text.strip().rstrip(".!?")  # as you said it; commands are matched in lower case
        text = original.lower()
        log(f"YOU: {original}")
        self.emit("heard", original)
        a, say = self.actions, self.voice.say
        sk, mem = self.skills, self.memory
        off = set(self.cfg.get("builtins_off") or [])

        def on(group):
            return group not in off

        self._brain_text = text  # skills offer the brain their tools when their app is named in it (skillkit)
        cancel = text in ("never mind", "nevermind", "cancel", "nothing", "stop", "be quiet", "quiet", "shut up",
                          "stop talking", "enough", "silence", "hush")

        # ---- a skill asked you something ("Discord or Discord PTB?"): this is the answer, whatever it says ----
        if self.skillset.waiting():
            if cancel:
                self.skillset.forget_question()
                return
            return say(self.skillset.handle(original))

        # ---- your own voice commands come first, so they win over anything built in ----
        cmd = shortcuts.find(self.cfg.get("voice_commands"), text)
        if cmd:
            return say(self.run_voice_command(cmd))
        # ... and so do your own names for apps and websites (Shortcuts page), before any skill
        m = OPEN_WORDS.match(text)
        if m:
            reply = a.open_own(m.group(1).strip())
            if reply:
                return say(reply)

        if cancel:
            return

        # ---- Mirage itself ----
        if on("mirage"):
            if re.fullmatch(r"(shut ?down|exit|quit|go to sleep|goodbye)( yourself| mirage)?|turn (yourself|mirage) off|"
                            r"turn off (yourself|mirage)", text):
                say("Shutting down. Goodbye.")
                time.sleep(2.5)
                self.emit("quit")
                self.stop()
                return
            if re.fullmatch(r"(open|show) (your )?(settings|yourself|yourselves|the app|your window|mirage|the interface)|"
                            r"show (yourself|yourselves|up)", text):
                self.emit("show_window")
                return say("Here I am.")
            if re.fullmatch(r"(mute (the |your )?(mic|microphone)|stop listening)", text):
                say("Microphone muted. Unmute me in the app.")
                self.set_muted(True)
                return

        # ---- memory ----
        # ---- quiet mode ("do not disturb") ----
        if on("quiet"):
            pr = self.presence
            if pr.DND_OFF.fullmatch(text) and not re.fullmatch(r"i'?m (?:back|free)(?: now)?", text):
                was_on = float(self.cfg.get("dnd_until", 0) or 0) > time.time()
                self.update_config({"dnd_until": 0})
                return say("Okay, I can speak up again." if was_on else "I'm not in quiet mode.")
            if pr.DND_OFF.fullmatch(text) and float(self.cfg.get("dnd_until", 0) or 0) > time.time():
                self.update_config({"dnd_until": 0})
                return say("Welcome back. I can speak up again.")
            m = pr.DND_ON.fullmatch(text)
            if m:
                until = pr.dnd_until(m.group(1) or "", parse_duration, sk.parse_when)
                self.update_config({"dnd_until": until.timestamp()})
                return say(f"Okay, I won't speak up on my own until {self.dnd_text()}. Your reminders still come through.")
            if re.fullmatch(r"(?:are you|is) (?:in )?(?:quiet mode|do not disturb)(?: on)?|why (?:are you|have you been) (?:so )?quiet", text):
                why = self.nudger.good_moment()
                if self.dnd_text():
                    return say(f"Quiet mode is on until {self.dnd_text()}.")
                return say("Quiet hours are on right now." if why == "quiet hours" else
                           f"Something's full screen ({self.gaming}), so I'm keeping quiet." if self.gaming else
                           "No, I'm not in quiet mode.")

        if on("memory"):
            m = re.match(r"^(?:please )?(?:remember|don'?t forget|note) (?:that )?(.+)$", text)
            if m and not text.startswith("remember to remind"):
                if not mem.remember(as_said(original, m)):
                    return say("I don't keep passwords, codes or card numbers. Keep those somewhere safe instead.")
                return say("Got it. I'll remember that.")
            m = re.match(r"^forget (?:that |about )?(.+)$", text)
            if m:
                return say(self.forget(m.group(1)))
            if re.fullmatch(r"(?:get to know me|interview me|ask me (?:some |a few )?questions(?: about me)?|"
                            r"learn about me|let'?s get to know each other)", text):
                return say(self.interview())
            if re.fullmatch(r"what do you (?:remember|know)(?: about me)?|what have you learned about me|"
                            r"who am i|tell me about (?:myself|me)", text):
                facts = mem.me_facts(40)
                if not mem.facts():
                    return say("Nothing yet. Tell me things, or say get to know me.")
                if self.brain.available():
                    return say(self.brain.ask("In two or three sentences, tell me what you know about me."))
                return say("Here's some of it. " + ". ".join(sk.spoken_fact(f["text"]) for f in (facts or mem.facts())[-4:]) + ".")
            m = re.fullmatch(r"what (?:did|have) (?:we|i) (?:talk(?:ed)? about|say|said|ask(?:ed)? you|chat(?:ted)? about)"
                             r"(?: (today|yesterday|earlier(?: today)?|this week|last week|this morning|(?:on |last )?\w+day))?",
                             text)
            if m and self.chats:
                when = m.group(1) or "today"
                rows = self.chats.search("", when, 25)
                if not rows:
                    return say(f"We didn't talk {when}." if when not in ("today", "earlier") else "We haven't talked yet today.")
                if self.brain.available():
                    return say(self.brain.ask(f"{original}\n\n(Our conversations {when}, for you to summarise briefly:\n"
                                              f"{self.recall.chats_text(list(reversed(rows)))})"))
                return say("You asked me: " + "; ".join(r["you"] for r in list(reversed(rows))[:5]) + ".")
            m = re.match(r"^(?:what do you (?:remember|know) about|what did i (?:say|tell you) about|"
                         r"search (?:in )?my notes (?:for|about)|search notes for|look in my notes for|"
                         r"find (?:in )?my notes(?: about)?|check my notes (?:for|about)) (.+)$", text)
            if m:
                if self.brain.available():
                    return say(self.brain.ask(original))
                hits = mem.search(m.group(1), 3)
                if not hits:
                    return say(f"I don't remember anything about {m.group(1)}.")
                parts = [sk.spoken_fact(text) for source, text in hits[:2]]
                return say("Here's what I have: " + ". ".join(p.rstrip(".") for p in parts)[:320] + ".")

        # ---- skills: the one that owns this command carries it out (GLOSSARY: owner) ----
        reply = self.skillset.handle(original)
        if reply is not None:
            return say(reply)

        # ---- nothing opened it: a skill that would, or the brain ----
        m = OPEN_WORDS.match(text)
        if m:
            target = m.group(1).strip()
            need = self.skillset.needs(text, self.skill_catalog)
            if need:
                return say(self.needs_skill(need))
            if not self.brain.available():
                return say(f"I couldn't find {target} on this PC.")

        # ---- time and date ----
        if on("time"):
            if re.fullmatch(r"(?:what time is it|what'?s the time|what is the time|tell me the time|time)(?: now| right now)?", text):
                return say(a.tell_time())
            if re.fullmatch(r"(?:what day is it|what'?s the date|what is the date|what'?s today|what day is today|"
                            r"what'?s today'?s date|date)(?: today)?", text):
                return say(a.tell_date())

        if on("greetings") and re.fullmatch(r"(hello|hi|hey)( there)?", text):
            return say("Hello. What can I do for you?")

        need = self.skillset.needs(text, self.skill_catalog)
        if need and (need[2] or not self.brain.available()):
            return say(self.needs_skill(need))
        if need:  # told with the question itself: the brain would rather say "done" than that it can't
            return say(self.brain.ask(
                f"{original}\n\n(Note from Mirage, not from the user: the skill called \"{need[0]}\" does things like this, but "
                f"the user has to {need[1]} it on the Skills page first. If this asks you to do such a thing, you can't and "
                f"nothing happens: say so in one sentence, with that name. If it's only a question, just answer it.)"))
        say(self.brain.ask(original))

    @staticmethod
    def needs_skill(need) -> str:
        name, how, _ = need
        if how == "add":
            return f"I need the {name} skill for that. Add it on the Skills page, then ask me again."
        return f"The {name} skill is switched off. Switch it on on the Skills page, then ask me again."


# Built-in command groups, shown on the Shortcuts page where each can be turned off
BUILTIN_GROUPS = [
    ("mirage", "Mirage itself", ["shut down", "show yourself", "mute the mic"]),
    ("memory", "Memory", ["remember that my favourite colour is purple", "forget about my colour", "what do you know about me",
                          "get to know me", "what did we talk about yesterday"]),
    ("time", "Time and date", ["what time is it", "what's the date"]),
    ("quiet", "Quiet mode", ["do not disturb for 2 hours", "quiet mode until 6 pm", "you can talk again"]),
    ("greetings", "Greetings", ["hello"]),
]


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
