"""
Where Mirage keeps things, its version, its log, and your settings (config.json): loading, saving and rescuing them.
"""

import json
import os
import platform
import threading
import time
from datetime import datetime
from pathlib import Path

import paths


BASE_DIR = paths.APP_DIR                # Mirage's code
DATA_DIR = paths.DATA                   # your settings and downloads (%LOCALAPPDATA%\Mirage)
CONFIG_PATH = DATA_DIR / "config.json"
LOG_PATH = DATA_DIR / "mirage.log"
SYSTEM = platform.system()  # "Windows", "Darwin", "Linux"
# Updates: see updater.py (published GitHub releases only, installed with a way back).


def read_version() -> str:
    try:
        return (BASE_DIR / "version.txt").read_text(encoding="utf-8").strip() or "0.0.0"
    except Exception:
        return "0.0.0"


VERSION = read_version()


# --------------------------------------------------------------------------- #
# Logging
# --------------------------------------------------------------------------- #
def log(msg: str) -> None:
    line = f"[{datetime.now():%H:%M:%S}] {msg}"
    try:
        print(line, flush=True)
    except Exception:
        pass
    try:
        if LOG_PATH.exists() and LOG_PATH.stat().st_size > 2_000_000:
            LOG_PATH.unlink()
        with open(LOG_PATH, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:
        pass


def migrate_from_app_folder():
    """Mirage before 3.0 kept your settings next to its code. Move them to the data folder, once, so the installed
    app (and any later update) finds them."""
    if DATA_DIR == BASE_DIR:
        return
    import shutil
    try:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
    except Exception:
        return
    moved = []
    for name in ("config.json", "reminders.json", "model"):
        old, new = BASE_DIR / name, DATA_DIR / name
        if old.exists() and not new.exists():
            try:
                shutil.move(str(old), str(new))
                moved.append(name)
            except Exception as e:
                log(f"Couldn't move {name} to {DATA_DIR}: {e}")
    # notes from before 3.0 (a "memory" folder here) are brought into Mirage's memory by Engine._import_old_notes
    if moved:
        log(f"Moved {', '.join(moved)} to {DATA_DIR}.")


migrate_from_app_folder()


# --------------------------------------------------------------------------- #
# Config
# --------------------------------------------------------------------------- #
# Only for a brand-new install: someone who already uses Mirage keeps what they had
NEW_INSTALL = {"setup_done": False, "seen_version": VERSION}  # no "what's new" on day one

DEFAULT_CONFIG = {
    "wake_words": ["mirage", "mirages", "my rage", "mirror"],
    "command_timeout_seconds": 6,
    "follow_up": True,             # keep listening after a reply, so you can carry on without the wake word
    "follow_up_seconds": 8,
    "barge_in": True,              # talk over Mirage to cut it off (works best with a headset)
    "auto_learn": True,            # Mirage's own brain notices lasting facts about you in conversations
    "chat_history": True,          # keep a searchable history of conversations on this PC
    "nudges": True,                # Mirage may speak up on its own (dates, due tasks, to-dos)
    "quiet_hours": True,
    "quiet_from": 23,              # no speaking up on its own from this hour…
    "quiet_to": 8,                 # …until this one
    "quiet_in_games": True,        # stay quiet and hide the hologram while something runs full screen
    "break_reminders": False,
    "break_minutes": 90,
    "dnd_until": 0,                # "do not disturb" until this time
    "input_device": None,          # None = system default microphone
    "voice_engine": "windows",     # "windows", "mirage" (Mirage's own AI voice) or "voicestudio"
    "kokoro_voice": "af_bella",    # Mirage's own voice (Kokoro), see speech.VOICES
    "voice_pitch": 0,              # semitones, -6 to 6
    "voice_robot": 0,              # 0 to 100: how robotic the hologram sounds
    "voice_id": "",                # "" = system default voice
    "voicestudio_url": "http://localhost:3900",
    "voicestudio_voice": "",       # VoiceStudio voice/profile id ("" = its default)
    "voice_rate": 185,
    "voice_volume": 1.0,
    "speak_replies": True,
    "wake_sound": True,
    "close_to_tray": True,
    "hologram_enabled": True,
    "hologram_corner": "bottom-right",   # top-left, top-right, bottom-left, bottom-right
    "hologram_size": "medium",           # small, medium, large
    "hologram_style": "orb",             # "orb" or "logo" (the purple headband)
    "subtitles_enabled": True,           # show Mirage's replies as text under the hologram
    "subtitles_show_you": False,         # also show what you said
    "spotify_playlists": {},             # before 3.3: name -> Spotify link; the Spotify skill takes them over
    "brain": "local",                    # "local" (Mirage's own AI), "claude_code", "api" or "off"
    "local_model": "qwen3.5-9b",         # see local_brain.MODELS
    "brain_idle_minutes": 5,             # the local brain hands graphics memory back after this long unused
    "think_hard_claude": True,           # "think hard ..." goes to Claude when Claude Code is set up
    "personality": "",                   # how Mirage should come across, in the user's words
    "claude_model": "haiku",             # haiku (fast), sonnet (balanced), opus (smartest)
    "claude_power": False,               # let Claude Code run commands and edit files
    "voice_commands": [],                # your own shortcuts: {"phrase", "action", "target"}
    "builtins_off": [],                  # built-in command groups you turned off (see BUILTIN_GROUPS)
    "skills_off": [],                    # installed skills you switched off (skillkit)
    "skills_picked": False,              # the skill picker has been shown (new installs: in the first-run setup)
    "setup_done": True,                  # the first-run setup has been shown (new installs start with False)
    "anthropic_api_key": "",
    "anthropic_model": "claude-haiku-5-5",
    "update_repo": "",             # "" = use updater.UPDATE_REPO
    "github_token": "",            # read-only key, only needed if the repository is private
    "check_updates_on_start": True,
    "seen_version": "",            # the version whose "what's new" you've seen ("" = from before Mirage kept track)
    "websites": {
        "youtube": "https://www.youtube.com",
        "google": "https://www.google.com",
        "gmail": "https://mail.google.com",
        "roblox": "https://www.roblox.com",
        "spotify": "https://open.spotify.com",
        "github": "https://github.com",
        "netflix": "https://www.netflix.com",
        "twitch": "https://www.twitch.tv",
        "reddit": "https://www.reddit.com",
        "chat gpt": "https://chatgpt.com",
        "claude": "https://claude.ai",
    },
    "apps": {
        "Windows": {
            "notepad": "notepad",
            "calculator": "calc",
            "file explorer": "explorer",
            "explorer": "explorer",
            "paint": "mspaint",
            "task manager": "taskmgr",
            "settings": "ms-settings:",
            "command prompt": "cmd",
            "discord": "discord:",
            "steam": "steam:",
            "spotify": "spotify:",
            "roblox studio": "roblox-studio:",
            "chrome": "chrome",
            "edge": "msedge",
        },
        "Darwin": {
            "notes": "Notes", "calculator": "Calculator", "finder": "Finder",
            "safari": "Safari", "chrome": "Google Chrome", "discord": "Discord",
            "spotify": "Spotify", "roblox studio": "RobloxStudio", "terminal": "Terminal",
        },
        "Linux": {
            "calculator": "gnome-calculator", "files": "nautilus",
            "terminal": "gnome-terminal", "firefox": "firefox",
        },
    },
}


config_problem = ""  # what to tell you when the settings file was damaged
READ_TRIES = 25      # how often to try a settings file another program has open (0.2 s apart)
_unread = False      # config.json couldn't be read: put it aside before saving over it


def read_settings(path) -> dict:
    """The settings in a file. ValueError when it's damaged, OSError when it can't be read right now."""
    cfg = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(cfg, dict) or not cfg:
        raise ValueError("there are no settings in it")
    return cfg


def _rescue_settings(defaults: dict, why: str, damaged: bool) -> dict:
    """config.json can't be used: put a damaged one aside (it's never thrown away) and go back to the last good copy."""
    global config_problem
    log(f"config.json can't be used ({why}).")
    if damaged:
        try:
            os.replace(CONFIG_PATH, _put_aside())
        except OSError as e:
            log(f"Couldn't put the damaged config.json aside: {e}")
    try:
        cfg = read_settings(CONFIG_PATH.with_name("config.last-good.json"))
        problem = "Your settings file was damaged, so I went back to the last good one."
    except (OSError, ValueError):
        cfg = defaults
        problem = ("Your settings file was damaged and there was no good copy, so the settings are back to normal. "
                   "The damaged file is kept in Mirage's data folder.")
    if damaged:
        config_problem = problem
    return cfg


def _put_aside() -> Path:
    return CONFIG_PATH.with_name(f"config.damaged-{datetime.now():%Y%m%d-%H%M%S}.json")


def load_config() -> dict:
    global _unread
    defaults = json.loads(json.dumps(DEFAULT_CONFIG))
    if not CONFIG_PATH.exists():
        defaults.update(json.loads(json.dumps(NEW_INSTALL)))
        save_config(defaults)
        log("New install: created settings.")
        return defaults
    cfg, why, damaged = None, "", False
    for _ in range(READ_TRIES):
        try:
            cfg = read_settings(CONFIG_PATH)
            break
        except OSError as e:  # another program has it open: that isn't damage
            why = str(e)
            time.sleep(0.2)
        except ValueError as e:
            why, damaged = str(e), True
            break
    rescued = cfg is None
    if rescued:
        cfg = _rescue_settings(defaults, why, damaged)
        _unread = not damaged
    else:
        try:  # these settings work: keep a copy to go back to
            good = CONFIG_PATH.with_name("config.last-good.json")
            tmp = good.with_suffix(".tmp")
            tmp.write_text(json.dumps(cfg, indent=2), encoding="utf-8")
            os.replace(tmp, good)
        except OSError as e:
            log(f"Couldn't keep a copy of the settings: {e}")
    if "setup_done" not in cfg:  # settings from before 3.0: this person already set Mirage up
        cfg["setup_done"] = True
        cfg.setdefault("builtins_off", [])
    for k, v in defaults.items():
        cfg.setdefault(k, v)
    if not isinstance(cfg["apps"], dict):
        cfg["apps"] = json.loads(json.dumps(DEFAULT_CONFIG["apps"]))
    cfg["apps"].setdefault(SYSTEM, {})
    if damaged:
        try:
            save_config(cfg)
        except OSError as e:
            log(f"Couldn't save settings: {e}")
    return cfg


_save_lock = threading.Lock()  # settings are saved from several threads


def save_config(cfg: dict) -> None:
    with _save_lock:
        _save_config(cfg)


def _save_config(cfg: dict) -> None:
    global _unread
    CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    if _unread:  # these settings were never read: keep them (while that fails, nothing is saved over them either)
        import shutil
        if CONFIG_PATH.exists():
            shutil.copyfile(CONFIG_PATH, _put_aside())
        _unread = False
    tmp = CONFIG_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(dict(cfg), indent=2), encoding="utf-8")
    for attempt in range(10):
        try:
            return os.replace(tmp, CONFIG_PATH)
        except PermissionError:  # another program (a virus scanner, a backup) has it open for a moment
            if attempt == 9:
                raise
            time.sleep(0.05)
