"""
Which part of Mirage answers a command, in order (Commands.handle), and the commands that are Mirage's own. Commands is a
part of the Engine (mirage.py), in a file of its own.
"""

import re
import subprocess
import time
import webbrowser
from pathlib import Path

import replies
import shortcuts
from settings import SYSTEM, log
from actions import parse_duration


OPEN_WORDS = re.compile(r"^(?:open|launch|start|go to) (.+)$")  # "open discord": your names, then skills, then sites


def as_said(original: str, m, group=1) -> str:
    """The words a pattern found in the lower-case text, with the capitals you used."""
    a, b = m.span(group)
    return original[a:b] if original[a:b].lower() == m.group(group) else m.group(group)


# Built-in command groups, shown on the Shortcuts page where each can be turned off
BUILTIN_GROUPS = [
    ("mirage", "Mirage itself", ["shut down", "show yourself", "mute the mic"]),
    ("memory", "Memory", ["remember that my favourite colour is purple", "forget about my colour", "what do you know about me",
                          "get to know me", "what did we talk about yesterday"]),
    ("time", "Time and date", ["what time is it", "what's the date"]),
    ("quiet", "Quiet mode", ["do not disturb for 2 hours", "quiet mode until 6 pm", "you can talk again"]),
    ("greetings", "Greetings", ["hello"]),
]


class Commands:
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
                    return say(self.think("In two or three sentences, tell me what you know about me."))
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
                    return say(self.think(f"{original}\n\n(Our conversations {when}, for you to summarise briefly:\n"
                                              f"{self.recall.chats_text(list(reversed(rows)))})"))
                return say("You asked me: " + "; ".join(r["you"] for r in list(reversed(rows))[:5]) + ".")
            m = re.match(r"^(?:what do you (?:remember|know) about|what did i (?:say|tell you) about|"
                         r"search (?:in )?my notes (?:for|about)|search notes for|look in my notes for|"
                         r"find (?:in )?my notes(?: about)?|check my notes (?:for|about)) (.+)$", text)
            if m:
                if self.brain.available():
                    return say(self.think(original))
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
            return say(self.think(
                f"{original}\n\n(Note from Mirage, not from the user: the skill called \"{need[0]}\" does things like this, but "
                f"the user has to {need[1]} it on the Skills page first. If this asks you to do such a thing, you can't and "
                f"nothing happens: say so in one sentence, with that name. If it's only a question, just answer it.)"))
        say(self.think(original))

    def think(self, text):
        """The brain's answer, said as it's written."""
        import brains
        try:
            return self.brain.ask(text, say=replies.Reply(self, brains._speakable))
        finally:
            self.voice.end_parts()

    @staticmethod
    def needs_skill(need) -> str:
        name, how, _ = need
        if how == "add":
            return f"I need the {name} skill for that. Add it on the Skills page, then ask me again."
        return f"The {name} skill is switched off. Switch it on on the Skills page, then ask me again."
