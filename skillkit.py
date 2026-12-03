"""
Running skills: loading the installed ones, finding the one owner of a command, letting a skill ask you something,
and offering skills' tools to the brain. Words used here are defined in GLOSSARY.md.

A skill is a folder with skill.json (what it is) and skill.py, which defines:

    class Skill:
        def __init__(self, mirage): ...            # mirage: the helpers (see Helpers below)
        def claim(self, text):                     # -> None, or (how sure 0-3, 0 = only if no other skill wants it;
            ...                                    #    the function that does it, returning what to say; "" = nothing)
        def tools(self): ...                       # optional: [(name, description, {argument: str})] for the brain
        def run_tool(self, name, args): ...        # optional: -> text for the brain
        def page(self, name): ...                  # optional: a page of the Skills screen, as data (see ui)
        def action(self, name, payload): ...       # optional: a button or edit on that page -> text or a new page
        def home(self): ...                        # optional: what it shows under the orb on Home, as data (see home_items);
                                                   #    its buttons come back to action(name, {"key": the item's})
        def settings_changed(self, key): ...       # optional: one of its settings was changed in the app
        def stop(self): ...                        # optional: called before the skill is unloaded

skill.json says: id, name, version, min_mirage (the oldest Mirage it works with), summary, try (an example), icon,
and may say: names (what you call its app: "spotify"), apps (its programs: "spotify.exe"; press_in only works in
these), always_tools (offer its tools to the brain every time), phrases (what it answers to, for the Skills page),
suggest_for (patterns of commands it would do, for suggestions), imports ({its setting: a Mirage setting in
IMPORTABLE}, copied once), settings (simple settings the app shows) and pages.

The helpers a skill gets (Helpers): say, say_private, alarm, ask, confirm, said, start, open_link, media, is_open, press_in, work_in
(a session in its own app's window), pc (only with "pc": true in skill.json), choose, log, home_changed, settings, data_dir.
"""

import contextlib
import importlib.util
import json
import math
import re
import time
import unicodedata
from pathlib import Path

# What a skill may start. Each is passed to Windows as one name (never a command line), and only these shapes:
# a Start-menu app's id: a Store app (Name_hash!App), a desktop app's id, or a path (known-folder GUID or drive)
AUMID = re.compile(r"shell:AppsFolder\\(?:[A-Za-z]:\\)?(?!\\)[\w.\-!{}\\ ()+',#\[\]]{1,200}")
STEAM = re.compile(r"steam://(?:rungameid|run)/\d{1,12}")
EPIC = re.compile(r"com\.epicgames\.launcher://apps/[\w%.\-]{1,200}\?action=launch&silent=true")
SPOTIFY = re.compile(r"spotify:(?:(?:playlist|album|artist|track|show|episode):[A-Za-z0-9]{1,40}|search:[\w%.\-~]{1,600})?")
# what Helpers.media and Helpers.press_in accept
MEDIA_KEYS = ("play", "pause", "next", "previous", "volume up", "volume down", "mute")
APP_FILE = re.compile(r"[\w.\-]{1,60}\.exe")
KEY_COMBO = re.compile(r"[a-z0-9]{1,12}(?:\+[a-z0-9]{1,12}){0,3}")  # like ctrl+shift+s
OS_KEYS = {"win", "windows", "lwin", "rwin", "super", "cmd", "meta"}  # they reach Windows itself, not the app
# Mirage settings a skill may take over once (skill.json "imports"): only ones meant for it, never keys or secrets
IMPORTABLE = {"spotify_playlists", "weather_city", "todos", "reminders"}
# what Helpers.pc does (Screen control): Mirage's own window and screen code, with its safety checks
PC_ACTIONS = {"find", "window", "side_by_side", "list", "desktop", "type", "screenshot", "lock", "close", "look"}
WINDOW_HOWS = {"switch", "minimize", "maximize", "restore", "close", "left", "right", "other screen"}
FILE_KINDS = (".lnk", ".url", ".exe", ".appref-ms")
ACTION_NAME = re.compile(r"[a-z_]{1,40}")  # what a button on the Home page calls
QUESTION_TIME = 60  # seconds an unanswered question from a skill stays open


def launch_target_ok(target) -> bool:
    """Whether a skill may start this: a Start-menu/Store app, a Steam or Epic game, or an existing shortcut or program
    file on this PC. Never a command line, a network path or a web page (open_link is for those)."""
    t = str(target or "")
    if ".." in t or any(c in t for c in '"<>|^&;\r\n') and not EPIC.fullmatch(t):
        return False
    if AUMID.fullmatch(t):  # an app's own id; one that's a drive path is only a program or an app's folder
        return not re.match(r"^shell:AppsFolder\\[A-Za-z]:", t) or t.endswith("\\") or t.lower().endswith(".exe")
    if STEAM.fullmatch(t) or EPIC.fullmatch(t) or SPOTIFY.fullmatch(t):
        return True
    if t.startswith("\\\\") or "://" in t or not re.match(r"^[A-Za-z]:\\", t):
        return False
    p = Path(t)
    return p.suffix.lower() in FILE_KINDS and p.is_file()


def _line(value, most) -> str:
    return " ".join(value.split())[:most] if isinstance(value, str) else ""


def _short(value, most) -> str:
    s = _line(value, most + 1)
    return s if len(s) <= most else s[:most - 1].rstrip() + "…"


def _buttons(rows) -> list:
    out = []
    for b in rows if isinstance(rows, list) else []:
        name, label = (_line(b.get("action"), 60), _line(b.get("label"), 30)) if isinstance(b, dict) else ("", "")
        if label and ACTION_NAME.fullmatch(name):
            style = b.get("style")
            out.append({"action": name, "label": label} | ({"style": style} if style in ("primary", "danger") else {}))
    return out[:3]


def home_items(got) -> list:
    """What a skill's home() offers for the Home page, with only what the page knows:
    {"items": [{"key", "title", "sub", "icon" (a line icon's name), "rang" (it wants you now),
                "ends" and "secs" (it counts down to this time, of this many seconds),
                "cancel" (the action of its x, pressed twice) or "ask" ({"title", "choices": buttons}: the x asks which),
                "buttons": [{"action", "label", "style": "primary" or "danger"}]}],
     "more": {"label", "page": one of the skill's pages}}"""
    out = []
    rows = got.get("items") if isinstance(got, dict) else None
    for row in rows if isinstance(rows, list) else []:
        if not isinstance(row, dict) or not _line(row.get("key"), 80) or not _line(row.get("title"), 120):
            continue
        item = {"key": _line(row["key"], 80), "title": _short(row["title"], 120)}
        if _line(row.get("sub"), 120):
            item["sub"] = _short(row["sub"], 120)
        if re.fullmatch(r"[a-z]{1,20}", _line(row.get("icon"), 30)):
            item["icon"] = _line(row["icon"], 30)
        if row.get("rang"):
            item["rang"] = True
        ends, secs = row.get("ends"), row.get("secs")
        if all(isinstance(n, (int, float)) and not isinstance(n, bool) and math.isfinite(n) and n > 0 for n in (ends, secs)):
            item.update(ends=ends, secs=secs)
        if ACTION_NAME.fullmatch(_line(row.get("cancel"), 60)):
            item["cancel"] = _line(row["cancel"], 60)
        if _buttons(row.get("buttons")):
            item["buttons"] = _buttons(row["buttons"])
        ask = row.get("ask")
        if isinstance(ask, dict) and _line(ask.get("title"), 160) and _buttons(ask.get("choices")):
            item["ask"] = {"title": _short(ask["title"], 160), "choices": _buttons(ask["choices"])}
        out.append(item)
    return out[:8]


class Settings:
    """A skill's settings, kept as JSON in its data folder."""
    def __init__(self, path: Path):
        self.path = Path(path)
        try:
            self._d = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            self._d = {}

    def get(self, key, default=None):
        return self._d.get(key, default)

    def set(self, key, value):
        self._d[key] = value
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self._d, indent=2, ensure_ascii=False), encoding="utf-8")
        tmp.replace(self.path)


class AppGone(Exception):
    """The window a skill was working in isn't in front any more, so it must not press or type anything else."""


class AppSession:
    """A skill working in its own app's window (Helpers.work_in). Before every key press, typed text and look, the
    window must still be the one in front: nothing meant for it ever reaches another window."""
    def __init__(self, window):
        self._w = window

    def _check(self):
        if not self._w.front():
            raise AppGone("the window isn't in front any more")

    def keys(self, keys):
        keys = str(keys or "").lower()
        if not KEY_COMBO.fullmatch(keys) or OS_KEYS & set(keys.split("+")):
            raise ValueError(f"Mirage won't press {keys!r}.")
        self._check()
        self._w.keys(keys)

    def type(self, text):
        """Type one line of text. Never a line break or tab, which would be pressing Enter or Tab."""
        text = str(text or "")
        if not 0 < len(text) <= 500 or any(unicodedata.category(c) in ("Cc", "Cs", "Zl", "Zp") for c in text):
            raise ValueError("Mirage only types single lines of up to 500 letters here.")
        self._check()
        self._w.type(text)

    def title(self):
        """The window's title."""
        self._check()
        return self._w.title()

    def picture(self):
        """A picture (PIL) of the window."""
        self._check()
        return self._w.picture()

    def look(self, question):
        """What the brain sees in a picture of this window. It gets no tools and doesn't remember it: what's written in
        someone's app can't make Mirage do anything."""
        self._check()
        return self._w.look(str(question))

    def wait(self, seconds):
        time.sleep(max(0.0, min(float(seconds), 5.0)))


class Helpers:
    """The fixed set of things a skill may do (GLOSSARY: helpers)."""
    def __init__(self, skills: "SkillSet", sid: str, data_dir: Path, apps=(), pc=False, settings=None):
        self._s, self.id, self.data_dir = skills, sid, Path(data_dir)
        self._apps = {str(a).lower() for a in apps}  # the programs its skill.json says are its own
        self._pc = bool(pc)                           # its skill.json says "pc": true (Screen control)
        self.settings = settings or Settings(self.data_dir / "settings.json")

    def pc(self, action, **args):
        """The screen and windows, through Mirage's own safety-checked code (pc.py): only for a skill whose skill.json
        says "pc": true. Actions: find(name) -> is it open, window(how, name), side_by_side(a, b), list, desktop,
        type(text), screenshot, lock, close(tab), look(question) -> what the brain sees."""
        if not self._pc or action not in PC_ACTIONS:
            raise ValueError(f"Mirage won't let this skill do {action!r}.")
        if action == "window" and args.get("how") not in WINDOW_HOWS:
            raise ValueError(f"{args.get('how')!r} isn't something Mirage does to a window.")
        return self._s.env.pc(action, dict(args))

    def say(self, text):
        """Say something now (for a reply, return the text from claim's function instead)."""
        self._s.env.say(text)

    def say_private(self, text):
        """Say something that isn't Mirage's to keep (a message someone sent you): it's spoken and shown, but not put
        in the log, the chat history or the brain's memory."""
        if str(text or "").strip():
            self._s.env.say_private(str(text))

    def alarm(self, text):
        """Ring: two beeps, a notification, and Mirage says text (a timer or reminder going off). It comes through
        even when Mirage is keeping quiet."""
        text = " ".join(str(text or "").split())[:300]
        if text:
            self._s.env.alarm(text)

    def ask(self, question, on_answer):
        """Ask you something. Return what this returns (the question) as the reply; your next command goes to
        on_answer(text) instead, which returns what to say. "Never mind" or a minute's silence drops the question."""
        self._s._pending = (self.id, on_answer, time.time() + QUESTION_TIME)
        return question

    def confirm(self, question) -> bool:
        """Ask something out loud and wait for a clear yes (said or typed). Anything else, or silence, is a no."""
        return bool(self._s.env.confirm(" ".join(str(question).split())[:300]))

    def said(self, words) -> str:
        """Words from the current command with the capitals you used (claim gets everything in lower case)."""
        return self._s.said(words)

    def start(self, target):
        """Start an app or game (see launch_target_ok). Raises ValueError for anything else."""
        if not launch_target_ok(target):
            raise ValueError(f"Mirage won't start {target!r}.")
        self._s.env.start(target)

    def open_link(self, url):
        if not re.match(r"^https?://[^\s\"<>]+$", str(url or "")):
            raise ValueError("Only web links can be opened.")
        self._s.env.open_link(url)

    def choose(self, prompt, options):
        """Ask the brain to pick one of options for prompt. -> one of options, or None (no brain, or no good pick)."""
        return self._s.env.choose(prompt, list(options))

    def media(self, action):
        """Press a media key (one of MEDIA): it reaches whatever is playing, without bringing anything forward."""
        if action not in MEDIA_KEYS:
            raise ValueError(f"{action!r} isn't a media key.")
        self._s.env.media(action)

    def _own_app(self, app):
        app = str(app or "").lower()
        if not APP_FILE.fullmatch(app) or app not in self._apps:
            raise ValueError(f"{app!r} isn't this skill's app.")
        return app

    def is_open(self, app):
        """Whether the skill's own app (one its skill.json lists) has a window open."""
        return bool(self._s.env.is_open(self._own_app(app)))

    @contextlib.contextmanager
    def work_in(self, app, stay=False):
        """Work in the window of the skill's own app: it comes in front and you get an AppSession, or None when it
        isn't open. Afterwards the window you were using goes back in front, unless stay (you asked to see it).
        Raises AppGone when the window can't come in front, or doesn't stay there."""
        window = self._s.env.work_in(self._own_app(app))
        if window is None:
            yield None
            return
        try:
            yield AppSession(window)
        finally:
            window.done(bool(stay))

    def press_in(self, app, keys):
        """Press keys (like "ctrl+s") in the skill's own app (one its skill.json lists, like "spotify.exe"): its window
        comes forward for the key press and the one you were using goes back in front. False when it isn't open.
        Never the Windows key, which would reach Windows itself."""
        app, keys = str(app or "").lower(), str(keys or "").lower()
        bad = OS_KEYS & set(keys.split("+"))
        if not APP_FILE.fullmatch(app) or app not in self._apps or not KEY_COMBO.fullmatch(keys) or bad:
            raise ValueError(f"Mirage won't press {keys!r} in {app!r}.")
        return bool(self._s.env.press_in(app, keys))

    def home_changed(self):
        """What home() offers is different now: the Home page gets it anew."""
        self._s.tell_home()

    def log(self, msg):
        self._s.env.log(f"[{self.id}] {msg}")


class _Loaded:
    """One consistent set of loaded skills. load() replaces it whole, so a command handled while skills are being
    (re)loaded sees the old set or the new one, never half of each."""
    def __init__(self, skills=None, helpers=None, problems=None):
        self.skills = skills or {}      # id -> (manifest, Skill)
        self.helpers = helpers or {}    # id -> its Helpers
        self.problems = problems or {}  # id -> why it couldn't load

    def name(self, sid):
        return self.skills[sid][0].get("name", sid) if sid in self.skills else sid

    def says(self, sid, key) -> list:
        """A list from a skill's skill.json (names, apps, phrases...)."""
        return list(self.skills[sid][0].get(key, [])) if sid in self.skills else []


class SkillSet:
    def __init__(self, store, env, off=lambda: set()):
        """store: skillstore.Store. env: what Mirage gives skills (say, start, open_link, choose, log, foreground).
        off(): the ids of skills you switched off."""
        self.store, self.env, self.off = store, env, off
        self._now = _Loaded()
        self._pending = None  # (id, on_answer, until): a question a skill asked
        self._owners_path = Path(store.folder) / "owners.json"
        self._said = ""       # the command as you said it
        self._settings = {}   # id -> its Settings, the same ones through reloads
        self._home_broken = set()  # skills whose home() failed: said once, in the log

    @property
    def loaded(self) -> dict:
        """id -> (manifest, Skill) for every skill that loaded."""
        return self._now.skills

    # ---- loading ----
    def load(self):
        """(Re)load every installed skill. One that fails is left out, with the reason in problems(). The old ones are
        stopped first: two copies of one skill would both ring its timers."""
        new, off = _Loaded(), set(self.off() or ())
        self._stop(self._now)
        for sid, record in self.store.installed().items():
            if sid in off:
                continue  # a switched-off skill's code doesn't run at all
            folder = Path(self.store.folder) / sid
            try:
                manifest = dict(record)
                manifest.update(json.loads((folder / "skill.json").read_text(encoding="utf-8")))
                manifest["id"] = sid
                spec = importlib.util.spec_from_file_location(f"mirage_skill_{sid}", folder / "skill.py")
                module = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(module)
                data = Path(self.store.data_dir(sid))
                kept = self._settings.get(sid)
                if kept is None or not kept.path.exists():  # (gone when the skill was removed with its data)
                    kept = self._settings[sid] = Settings(data / "settings.json")
                helpers = Helpers(self, sid, data, manifest.get("apps", []), manifest.get("pc") is True, kept)
                # settings a skill takes over from Mirage's own (Spotify: your saved playlists), copied once
                for key, core_key in (manifest.get("imports") or {}).items():
                    if core_key in IMPORTABLE and helpers.settings.get(key) is None and hasattr(self.env, "config"):
                        value = self.env.config(core_key)
                        if value:
                            helpers.settings.set(key, value)
                            if hasattr(self.env, "taken_over"):
                                self.env.taken_over(core_key)  # never handed over again, even to the skill added anew
                new.skills[sid] = (manifest, module.Skill(helpers))
                new.helpers[sid] = helpers
            except Exception as e:
                new.problems[sid] = f"{type(e).__name__}: {e}"
                self.env.log(f"Skill {sid} couldn't load: {e}")
        asked = self._pending
        if asked and asked[0] and asked[0] not in new.skills:
            asked = None  # the skill that asked is gone
        self._now, self._pending, self._home_broken = new, asked, set()
        self.tell_home()

    def unload(self):
        old, self._now, self._pending = self._now, _Loaded(), None
        self._stop(old)
        self.tell_home()

    def _stop(self, now):
        for sid, (_, sk) in list(now.skills.items()):
            try:
                if hasattr(sk, "stop"):
                    sk.stop()
            except Exception as e:
                self.env.log(f"Skill {sid} didn't stop cleanly: {e}")

    def active(self, sid) -> bool:
        """That skill is added, switched on and running."""
        return sid in self._now.skills and sid not in set(self.off() or ())

    def problems(self) -> dict:
        return dict(self._now.problems)

    def _active(self, now):
        off = set(self.off() or ())
        return [(sid, m, sk) for sid, (m, sk) in now.skills.items() if sid not in off]

    def _safe(self, now, sid, fn, *args):
        """Run a skill's code; if it breaks, say so instead of breaking Mirage."""
        try:
            r = fn(*args)
            return "" if r is None else str(r)
        except Exception as e:
            self.env.log(f"Skill {sid} failed: {type(e).__name__}: {e}")
            return f"Sorry, something went wrong in the {now.name(sid)} skill. The log says what."

    # ---- commands ----
    def waiting(self) -> bool:
        """A skill asked you something and is waiting for the answer."""
        p = self._pending
        if p and time.time() > p[2]:
            self._pending = p = None
        return p is not None

    def forget_question(self):
        self._pending = None

    def handle(self, text):
        """What to say for a command a skill owns ("" = done, nothing to say), or None when no skill owns it."""
        now = self._now
        self._said = " ".join(str(text or "").split())
        t = self._said.lower()
        asked = self._pending if self.waiting() else None  # (skills may be reloaded at any moment)
        if asked:
            self._pending = None
            return self._safe(now, asked[0], asked[1], t)
        claims = []
        for sid, _, sk in self._active(now):
            try:
                c = sk.claim(t)
            except Exception as e:
                self.env.log(f"Skill {sid} couldn't look at {t!r}: {e}")
                continue
            if c:
                claims.append((int(c[0]), sid, c[1]))
        if not claims:
            return None
        best = self._one_owner(now, t, claims)
        if len(best) == 1:
            return self._safe(now, best[0][1], best[0][2])
        names = [now.name(c[1]) for c in best]
        key = t.split()[0]

        def answer(reply):
            pick = next((c for c, n in zip(best, names) if n.lower() in reply or c[1] in reply), None)
            if pick is None:
                return "I didn't catch which one. Say the command again."
            owners = self._owners()
            owners[key] = pick[1]
            self._owners_path.parent.mkdir(parents=True, exist_ok=True)
            self._owners_path.write_text(json.dumps(owners, indent=2), encoding="utf-8")
            return self._safe(now, pick[1], pick[2])
        self._pending = ("", answer, time.time() + QUESTION_TIME)
        return f"Should {', '.join(names[:-1])} or {names[-1]} do that? I'll remember."

    def said(self, words) -> str:
        """words as they were in the current command, capitals and all; as given when they aren't in it."""
        w = " ".join(str(words or "").split())
        i = self._said.lower().find(w.lower()) if w else -1
        got = self._said[i:i + len(w)] if i >= 0 else w
        return got if got.lower() == w.lower() else w

    def _one_owner(self, now, t, claims):
        """GLOSSARY, owner: the app you named wins: a skill you named ("... on spotify"), else a skill that's sure
        because you named its app or game exactly (claim 3: "play aim lab"); then the app you're using; then the surest
        claim; then the answer you gave before for this kind of command (its first word: "play", "pause")."""
        keen = [c for c in claims if c[0] > 0] or claims  # a claim of 0 only counts when nobody else wants it
        named = [c for c in keen if any(re.search(rf"\b{re.escape(n.lower())}\b", t) for n in now.says(c[1], "names"))]
        best = named or [c for c in keen if c[0] >= 3] or keen
        if len(best) > 1:
            front = (self.env.foreground() or "").lower()
            infront = [c for c in best if front and front in [a.lower() for a in now.says(c[1], "apps")]]
            best = infront or best
        top = max(c[0] for c in best)
        best = [c for c in best if c[0] == top]
        if len(best) > 1:
            before = self._owners().get(t.split()[0])
            best = [c for c in best if c[1] == before] or best
        return best

    def _owners(self) -> dict:
        try:
            return json.loads(self._owners_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    # ---- the brain ----
    def tools(self, text) -> list:
        """The skills' tools the brain gets for this command: from skills whose app you named or is in front, and
        from skills that always offer theirs (App opening: opening any app is its whole job). text None: every
        skill's tools (Claude Code keeps one session, so it gets them all)."""
        now = self._now
        t, front = str(text or "").lower(), (self.env.foreground() or "").lower() if text is not None else ""
        out = []
        for sid, m, sk in self._active(now):
            if not hasattr(sk, "tools"):
                continue
            seen = text is None or m.get("always_tools") or front in [a.lower() for a in m.get("apps", [])] or any(
                re.search(rf"\b{re.escape(n.lower())}\b", t) for n in m.get("names", []))
            if seen:
                out += self._safe_tools(sid, sk)
        return out

    def _safe_tools(self, sid, sk):
        try:
            return list(sk.tools())
        except Exception as e:
            self.env.log(f"Skill {sid} tools failed: {e}")
            return []

    def run_tool(self, name, args):
        """Run a skill's tool for the brain: its answer, or None when no skill has a tool by that name."""
        now = self._now
        for sid, _, sk in self._active(now):
            if hasattr(sk, "run_tool") and name in [t[0] for t in self._safe_tools(sid, sk)]:
                return self._safe(now, sid, sk.run_tool, name, dict(args or {}))
        return None

    def suggest(self, text, catalog):
        """The name of a skill you haven't added that would do this command, or None (GLOSSARY: suggestion)."""
        t, here = str(text or "").lower(), set(self.store.installed())
        for s in catalog or []:
            if s.get("id") in here:
                continue
            for pattern in s.get("suggest_for", []):
                try:
                    if re.search(pattern, t):
                        return s.get("name") or s.get("id")
                except re.error:
                    continue
        return None

    def needs(self, text, catalog):
        """(a skill's name, "add" or "switch on", sure) when this is something for a skill you don't have or switched off;
        sure: it's one of the skill's own phrases, like "set a timer for <time>". None when it isn't."""
        t = " ".join(str(text or "").lower().split())
        t = re.sub(r"^please ", "", t)
        here = self.store.installed()
        found = None
        rows = [(s, "add") for s in catalog or [] if s.get("id") not in here]
        rows += [(self._manifest(sid, rec), "switch on") for sid, rec in here.items() if sid not in self._now.skills]
        for m, how in rows:
            name = str(m.get("name") or m.get("id"))
            for p in m.get("phrases") or []:
                parts = [re.escape(x.lower()) for x in re.split(r"<[^>]*>", str(p))]
                if re.fullmatch(".+".join(parts), t):
                    return name, how, True
            for pattern in m.get("suggest_for") or []:
                try:
                    if re.search(pattern, t):
                        found = found or (name, how, False)
                except re.error:
                    continue
        return found

    # ---- the Home screen ----
    def tell_home(self):
        if hasattr(self.env, "home_changed"):
            self.env.home_changed()

    def home(self) -> list:
        """What the skills show under the orb: [{"skill": id, "items": [...], "more": {...}}] (see home_items)."""
        now, out = self._now, []
        for sid, m, sk in self._active(now):
            if not hasattr(sk, "home"):
                continue
            try:
                got = sk.home()
                entry = {"skill": sid, "items": home_items(got)}
                more = got.get("more") if isinstance(got, dict) else None
                if isinstance(more, dict) and _line(more.get("label"), 40) and more.get("page") in [p.get("id") for p in m.get("pages", [])]:
                    entry["more"] = {"label": _line(more["label"], 40), "page": more["page"]}
            except Exception as e:
                if sid not in self._home_broken:
                    self._home_broken.add(sid)
                    self.env.log(f"Skill {sid} has nothing for Home: {type(e).__name__}: {e}")
                continue
            if entry["items"]:
                out.append(entry)
        return out

    def home_action(self, sid, name, key) -> str:
        """A button on the Home page: only one the skill offers there right now. -> what to show about it, or ""."""
        here = next((x["items"] for x in self.home() if x["skill"] == sid), [])
        row = next((i for i in here if i["key"] == key), {})
        offered = {row.get("cancel")} | {b["action"] for b in row.get("buttons", []) + row.get("ask", {}).get("choices", [])}
        if not name or name not in offered:
            return ""
        r = self.action(sid, name, {"key": key})
        return r if isinstance(r, str) else ""

    # ---- the Skills screen ----
    def info(self) -> list:
        """The installed skills for the Skills page: id, name, version, summary, try, icon, on, problem, pages,
        phrases, settings."""
        now, off = self._now, set(self.off() or ())
        out = []
        for sid, record in self.store.installed().items():
            m = now.skills[sid][0] if sid in now.skills else self._manifest(sid, record)  # (off, or it couldn't start)
            out.append({"id": sid, "name": m.get("name", sid), "version": record.get("version", ""),
                        "summary": m.get("summary", ""), "try": m.get("try", ""), "icon": m.get("icon", "apps"),
                        "owns": str(m.get("owns", "")),  # what of yours it keeps ("your to-dos"): asked about on removal
                        "on": sid not in off, "problem": now.problems.get(sid, ""),
                        "pages": m.get("pages", []), "phrases": m.get("phrases", []),
                        "settings": self._settings_view(now, sid)})
        return out

    def _manifest(self, sid, record) -> dict:
        try:
            m = json.loads((Path(self.store.folder) / sid / "skill.json").read_text(encoding="utf-8"))
            return dict(record, **m) if isinstance(m, dict) else record
        except (OSError, ValueError):
            return record

    def _settings_view(self, now, sid) -> list:
        """The simple settings a skill declares in skill.json, with their values: [{key, type, label, help, options,
        value}]. Types: toggle, text, choice."""
        if sid not in now.skills:
            return []
        values = now.helpers[sid].settings
        return [dict(s, value=values.get(s["key"], s.get("default")))
                for s in now.skills[sid][0].get("settings", []) if "key" in s]

    def set_setting(self, sid, key, value):
        now = self._now
        rows = {s["key"]: s for s in self._settings_view(now, sid)}
        if key not in rows:
            raise ValueError("That setting isn't there (is the skill switched on and working?).")
        kind = rows[key].get("type", "text")
        if kind == "toggle":
            value = bool(value)
        elif kind == "choice":
            if value not in [o[0] if isinstance(o, list) else o for o in rows[key].get("options", [])]:
                raise ValueError("Not one of the choices.")
        else:
            value = str(value or "")[:200]
        now.helpers[sid].settings.set(key, value)  # the skill reads it from here
        sk = now.skills[sid][1]
        if hasattr(sk, "settings_changed"):
            self._safe(now, sid, sk.settings_changed, key)

    def page(self, sid, name):
        """A page of a skill's settings, as data (see the Skills page in web/app.js)."""
        now = self._now
        sk = now.skills.get(sid, (None, None))[1]
        if sk is None or not hasattr(sk, "page"):
            return {"title": name, "intro": "This isn't available right now: the skill didn't start. The log says why.",
                    "items": []}
        try:
            return sk.page(name)
        except Exception as e:
            self.env.log(f"Skill {sid} page {name} failed: {e}")
            return {"title": name, "intro": "This page couldn't be shown. The log says why.", "items": []}

    def action(self, sid, name, payload):
        now = self._now
        sk = now.skills.get(sid, (None, None))[1]
        if sk is None or not hasattr(sk, "action"):
            return "That isn't available right now."
        try:
            return sk.action(name, payload or {})
        except Exception as e:
            self.env.log(f"Skill {sid} action {name} failed: {e}")
            return f"That didn't work: {e}"
