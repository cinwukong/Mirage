"""
Things Mirage does on the PC when a command or a skill asks (media keys, typing, screenshots, the time), and spoken
durations ("two and a half minutes").
"""

import re
import subprocess
import time
import webbrowser
from datetime import datetime
from pathlib import Path

from settings import SYSTEM, log


# --------------------------------------------------------------------------- #
# Actions Mirage can perform
# --------------------------------------------------------------------------- #
class Actions:
    def __init__(self, engine: "Engine"):
        self.engine = engine

    @property
    def cfg(self):
        return self.engine.cfg

    def say(self, text):
        self.engine.voice.say(text)

    def _keys(self):
        try:
            import pyautogui
            pyautogui.FAILSAFE = False
            return pyautogui
        except Exception as e:
            log(f"pyautogui unavailable: {e}")
            return None

    def open_own(self, name: str) -> str:
        """One of your own names from the Shortcuts page: an app started exactly as you entered it, or a website. ""
        when it isn't one of yours, so skills (App opening) and the rest get the command."""
        key = name.lower().strip()
        sites = {k.lower(): v for k, v in (self.cfg.get("websites") or {}).items()}
        if key in sites:
            webbrowser.open(sites[key])
            return f"Opening {name}."
        target = {k.lower(): v for k, v in (self.cfg.get("apps") or {}).get(SYSTEM, {}).items()}.get(key)
        if not target:
            return ""
        try:
            if SYSTEM == "Windows":
                import apps
                apps.start(target)  # one name to Windows, never a command line
            elif SYSTEM == "Darwin":
                subprocess.Popen(["open", "-a", target])
            else:
                subprocess.Popen([target])
            return f"Opening {name}."
        except Exception as e:
            log(f"Opening your app {name!r} failed: {e}")
            return f"I couldn't open {name}. Check it under Shortcuts in the app."

    def media(self, action: str) -> str:
        keys = {
            "volume up": ("volumeup", 5), "volume down": ("volumedown", 5),
            "mute": ("volumemute", 1), "unmute": ("volumemute", 1),
            "pause": ("playpause", 1), "play": ("playpause", 1), "resume": ("playpause", 1),
            "next": ("nexttrack", 1), "previous": ("prevtrack", 1),
        }
        if action not in keys:
            return ""
        pg = self._keys()
        if not pg:
            return "I can't control media keys on this computer."
        key, times = keys[action]
        for _ in range(times):
            pg.press(key)
        return "" if action in ("volume up", "volume down") else "Done."

    def type_text(self, text: str) -> str:
        pc = self.engine.pc
        if pc.WINDOWS:
            try:
                kind, name, password = pc.focused_info()
                if password or pc.SECRET.search(name or ""):
                    return "That's a password box. Type that one yourself."
                time.sleep(0.3)
                pc.type_unicode(text)  # any letters (å, ä, ö…), whatever the keyboard layout
                return ""
            except Exception as e:
                log(f"Typing failed, trying the simple way: {e}")
        pg = self._keys()
        if not pg:
            return "I can't type on this computer."
        time.sleep(0.5)
        pg.write(text, interval=0.02)
        return ""

    def screenshot(self) -> str:
        pg = self._keys()
        if not pg:
            return "I can't take screenshots on this computer."
        folder = Path.home() / "Pictures" / "Mirage"
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"screenshot_{datetime.now():%Y-%m-%d_%H-%M-%S}.png"
        pg.screenshot(str(path))
        return "Screenshot saved in Pictures, Mirage."

    def close_window(self) -> str:
        pg = self._keys()
        if not pg:
            return "I can't do that on this computer."
        pg.hotkey("command", "q") if SYSTEM == "Darwin" else pg.hotkey("alt", "f4")
        return ""

    def lock(self) -> str:
        if SYSTEM == "Windows":
            subprocess.Popen(["rundll32.exe", "user32.dll,LockWorkStation"])
        elif SYSTEM == "Darwin":
            subprocess.Popen(["pmset", "displaysleepnow"])
        else:
            subprocess.Popen(["loginctl", "lock-session"])
        return "Locking."

    def tell_time(self) -> str:
        return f"It's {datetime.now().strftime('%H:%M')}."

    def tell_date(self) -> str:
        return f"Today is {datetime.now().strftime('%A, %B %d')}."


# --------------------------------------------------------------------------- #
# Spoken-number helpers
# --------------------------------------------------------------------------- #
NUM_WORDS = {
    "zero": 0, "a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5,
    "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10, "eleven": 11,
    "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15, "sixteen": 16,
    "seventeen": 17, "eighteen": 18, "nineteen": 19, "twenty": 20, "thirty": 30,
    "forty": 40, "fifty": 50, "sixty": 60, "ninety": 90,
}


def parse_duration(text: str) -> int:
    """'five minutes', 'one hour and thirty minutes', 'two and a half minutes', '90 seconds'."""
    tokens = text.replace("-", " ").split()
    seconds = 0.0
    for i, tok in enumerate(tokens):
        if not re.fullmatch(r"(hours?|minutes?|mins?|seconds?|secs?)", tok):
            continue
        unit = 3600 if tok.startswith("h") else 60 if tok.startswith("m") else 1
        j, n, found = i - 1, 0.0, False
        while j >= 0:
            w = tokens[j]
            if w == "half":
                n += 0.5; found = True
                if j - 1 >= 0 and tokens[j - 1] in ("a", "an"):
                    j -= 1
                if j - 1 >= 0 and tokens[j - 1] == "and":
                    j -= 1
            elif w.isdigit():
                n += int(w); found = True
            elif w in NUM_WORDS:
                n += NUM_WORDS[w]; found = True
            else:
                break
            j -= 1
        seconds += (n if found else 0) * unit
    return int(seconds)
