"""
Spotify: plays your saved playlists and anything you ask for, and pauses, skips, shuffles, repeats and likes, all by
voice. Connected to Spotify's Web API (Premium, a one-time login with the owner's Client ID), everything happens in
the background. Not connected or offline, it uses Spotify's own links (spotify:playlist:..., spotify:search:...), the
media keys and Spotify's keyboard shortcuts (docs/research/spotify-keyboard-shortcuts.md).

Pause and skip are only claimed when Spotify is what's playing (its window title is the song while it plays), so a
video in the browser still gets them. "Play <something>" is claimed lightly: a game you named (App opening) or one of
your own shortcuts comes first.
"""

import re
import sys
import time
from pathlib import Path
from urllib.parse import quote

GREEN = (30, 215, 96)  # Spotify's play button
NAMED = re.compile(r"\bspotify\b")

WHATS_PLAYING = re.compile(r"what(?:'s| is) (?:playing|this song)(?: on spotify)?|what song is (?:this|playing)|"
                           r"which song is this|what(?:'s| is) the song")
SHUFFLE = re.compile(r"(?:turn (?:on|off) )?shuffle(?: on| off)?(?: on spotify| spotify)?|shuffle spotify")
REPEAT = re.compile(r"(?:turn (?:on|off) )?repeat(?: on| off)?(?: on spotify| spotify)?(?: this song)?")
LIKE = re.compile(r"(?:i )?like this song|like this|save this song|add this (?:song )?to my liked songs|"
                  r"like (?:the|this) song on spotify")
PAUSE = re.compile(r"(?:pause|pause playing|stop playing)(?: the| my| this)?(?: music| song| spotify| playlist| track)?"
                   r"(?: on spotify)?|(?:stop|turn off|shut off)(?: the| my| this)? (?:music|song|spotify|playlist|track)"
                   r"(?: on spotify)?")
RESUME = re.compile(r"(?:play|resume|start|unpause|continue)(?: the| my)? (?:music|song|spotify|playlist)|play spotify|"
                    r"resume|unpause|resume spotify|continue playing")
NEXT = re.compile(r"(?:play (?:the )?)?(?:next|skip)(?: this| the)?(?: song| track)?(?: on spotify)?")
PREVIOUS = re.compile(r"(?:play (?:the )?)?previous(?: song| track)?(?: on spotify)?|(?:play )?the (?:previous|last) song|"
                      r"last (?:song|track)|go back a (?:song|track)")
VOLUME = re.compile(r"(?:turn )?spotify (up|down)|(?:make )?spotify (louder|quieter)|turn (up|down) spotify")
PLAYLIST = re.compile(r"(?:play|put on|start|open|go to|switch to|change to|(?:switch|change) (?:the )?(?:playlist|music) to) "
                      r"(.+?)(?: playlist)?(?: on spotify)?")
PLAY = re.compile(r"(?:play|put on) (.+)")
NOT_A_SONG = re.compile(r"(?:it|pause|that|this|something|music|the music)")  # "play it": a control, not a search


def to_uri(link: str) -> str:
    """open.spotify.com links (playlist, album, artist, track, show, episode) -> spotify:<kind>:<id>, else ""."""
    link = (link or "").strip()
    m = re.search(r"open\.spotify\.com/(?:intl-[\w-]+/)?(playlist|album|artist|track|show|episode)/([A-Za-z0-9]+)", link)
    if m:
        return f"spotify:{m.group(1)}:{m.group(2)}"
    m = re.fullmatch(r"spotify:(playlist|album|artist|track|show|episode):([A-Za-z0-9]+)", link)
    return link if m else ""


def locate_button(img):
    """Where the round green play button is in a picture of Spotify's page, or None.
    Looks for green shapes that are round and button-sized (album art is bigger and square)."""
    img = img.convert("RGB")
    step = 2
    small = img.resize((img.width // step, img.height // step))
    w, h = small.size
    data = small.load()
    mask = bytearray(w * h)
    for y in range(h):
        for x in range(w):
            r, g, b = data[x, y]
            if abs(r - GREEN[0]) < 45 and abs(g - GREEN[1]) < 45 and abs(b - GREEN[2]) < 45:
                mask[y * w + x] = 1
    best = None
    seen = bytearray(w * h)
    for start in range(w * h):
        if not mask[start] or seen[start]:
            continue
        stack, seen[start] = [start], 1
        n, x0, y0, x1, y1 = 0, w, h, 0, 0
        while stack:
            i = stack.pop()
            n += 1
            x, y = i % w, i // w
            x0, y0, x1, y1 = min(x0, x), min(y0, y), max(x1, x), max(y1, y)
            for j in (i - 1, i + 1, i - w, i + w):
                if 0 <= j < w * h and mask[j] and not seen[j] and abs(j % w - x) <= 1:
                    seen[j] = 1
                    stack.append(j)
        bw, bh = (x1 - x0 + 1) * step, (y1 - y0 + 1) * step
        fill = n / ((x1 - x0 + 1) * (y1 - y0 + 1))
        # a round button 30-130 pixels across: about as tall as wide, filled like a circle (not a square)
        if 30 <= bw <= 130 and 30 <= bh <= 130 and abs(bw - bh) <= 0.2 * max(bw, bh) and 0.5 <= fill <= 0.86:
            if best is None or n > best[0]:
                best = (n, (x0 + x1 + 1) * step // 2, (y0 + y1 + 1) * step // 2)
    return best[1:] if best else None


class WindowsSpotify:
    """The Spotify app on this PC: its window, its links, the media keys and its keyboard shortcuts."""

    def __init__(self, mirage):
        self.m = mirage
        self._before = None

    def _window(self):
        """(hwnd, title) of Spotify's main window, or (None, None)."""
        if not sys.platform.startswith("win"):
            return None, None
        import ctypes
        import os
        from ctypes import wintypes
        u, k = ctypes.windll.user32, ctypes.windll.kernel32
        found = []

        @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        def each(hwnd, _):
            if not u.IsWindowVisible(hwnd):
                return True
            n = u.GetWindowTextLengthW(hwnd)
            if n <= 0:
                return True
            buf = ctypes.create_unicode_buffer(n + 1)
            u.GetWindowTextW(hwnd, buf, n + 1)
            pid = wintypes.DWORD()
            u.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            h = k.OpenProcess(0x1000, False, pid.value)
            if h:
                path = ctypes.create_unicode_buffer(520)
                size = wintypes.DWORD(520)
                if k.QueryFullProcessImageNameW(h, 0, path, ctypes.byref(size)) \
                        and os.path.basename(path.value).lower() == "spotify.exe":
                    found.append((hwnd, buf.value))
                k.CloseHandle(h)
            return True
        u.EnumWindows(each, 0)
        return found[0] if found else (None, None)

    def running(self):
        return self._window()[0] is not None

    def installed(self):
        """The Spotify app is on this PC: the Store version (its alias) or the one from spotify.com."""
        import os
        from pathlib import Path
        return any(Path(p).exists() for p in (
            Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft" / "WindowsApps" / "Spotify.exe",
            Path(os.environ.get("APPDATA", "")) / "Spotify" / "Spotify.exe"))

    def playing(self):
        """True/False, or None when Spotify isn't open. While it plays, its window title is the song."""
        hwnd, title = self._window()
        return None if hwnd is None else not title.lower().startswith("spotify")

    def now_playing(self):
        hwnd, title = self._window()
        return title if hwnd is not None and not title.lower().startswith("spotify") else ""

    def _wait(self, test, seconds):
        end = time.time() + seconds
        while time.time() < end:
            if test():
                return True
            time.sleep(0.3)
        return test()

    def open_uri(self, uri):
        import ctypes
        self._before = ctypes.windll.user32.GetForegroundWindow()
        was_running = self.running()
        self.m.start(uri)
        if self._wait(self.running, 15) and not was_running:
            time.sleep(2.5)  # just started: give it a moment, or the first key press is lost

    def press_play_button(self):
        """Press the big green play button on the page Spotify just opened. True if it then plays something new."""
        import ctypes
        from ctypes import wintypes
        from PIL import ImageGrab
        u = ctypes.windll.user32
        try:
            u.SetThreadDpiAwarenessContext(ctypes.c_void_p(-4))  # real pixels, so the click lands where we looked
        except Exception:
            pass
        hwnd, _ = self._window()
        if hwnd is None:
            return False
        u.ShowWindow(hwnd, 9)  # restore if minimised
        time.sleep(1.8)        # let the page load
        spot = None
        for _ in range(12):
            r = wintypes.RECT()
            u.GetWindowRect(hwnd, ctypes.byref(r))
            w, h = r.right - r.left, r.bottom - r.top
            if w >= 300 and h >= 300:
                # the main page only: not the library on the left, the side panel or the player at the bottom
                box = (r.left + int(w * 0.22), r.top + 60, r.right - int(w * 0.22), r.bottom - int(h * 0.16))
                found = locate_button(ImageGrab.grab(bbox=box, all_screens=True))
                spot = (box[0] + found[0], box[1] + found[1]) if found else None
            if spot:
                break
            time.sleep(0.5)
        if not spot:
            return False
        was = self.now_playing()
        self._click(*spot)
        ok = self._wait(lambda: self.playing() and self.now_playing() != was, 4)
        if not ok and not self.playing():  # that one was already playing and the click paused it
            self._click(*spot)
            time.sleep(0.8)
            ok = bool(self.playing())
        if ok and self._before and self._before != hwnd:
            u.ShowWindow(hwnd, 6)  # tuck Spotify away so you're back where you were
        return ok

    def _click(self, x, y):
        import ctypes
        from ctypes import wintypes
        u = ctypes.windll.user32
        old = wintypes.POINT()
        u.GetCursorPos(ctypes.byref(old))
        u.SetCursorPos(int(x), int(y))
        u.mouse_event(0x0002, 0, 0, 0, 0)  # left down
        u.mouse_event(0x0004, 0, 0, 0, 0)  # left up
        time.sleep(0.05)
        u.SetCursorPos(old.x, old.y)

    def media(self, action):
        self.m.media(action)

    def press(self, keys):
        return self.m.press_in("spotify.exe", keys)


class ApiError(Exception):
    """Spotify's Web API didn't do it (offline, logged out, no device...): the skill falls back to the old way."""


API = "https://api.spotify.com/v1"
ACCOUNTS = "https://accounts.spotify.com"
REDIRECT = "http://127.0.0.1:8765/callback"  # the owner's developer app lists exactly this
SCOPES = ("user-read-playback-state user-modify-playback-state user-read-currently-playing "
          "user-library-read user-library-modify")


class WebApi:
    """Spotify's Web API (needs Premium and a one-time login): everything happens in the background, no clicks.
    The Client ID comes from the owner's own developer app (the skill's settings); the login uses PKCE, so there's
    no secret. The token is kept in the skill's data folder and refreshed by itself."""

    def __init__(self, mirage, local):
        self.m, self.local = mirage, local
        self._token_file = Path(mirage.data_dir) / "token.json"

    # ---- logging in ----
    def client_id(self):
        return str(self.m.settings.get("client_id") or "").strip()

    def connected(self):
        return bool(self.client_id()) and self._token_file.exists()

    def disconnect(self):
        try:
            self._token_file.unlink()
        except OSError:
            pass

    def start_login(self, done):
        """Open Spotify's login in the browser and catch the answer on 127.0.0.1:8765. done(message) when it's over."""
        import base64
        import hashlib
        import http.server
        import secrets
        import threading
        from urllib.parse import urlencode, urlparse, parse_qs
        cid = self.client_id()
        if not re.fullmatch(r"[0-9a-f]{32}", cid):
            return "Paste your Client ID in the Spotify skill's settings first (32 letters and numbers)."
        verifier = secrets.token_urlsafe(64)[:96]
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
        state = secrets.token_urlsafe(16)
        got = {}

        class Answer(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                q = parse_qs(urlparse(self.path).query)
                ok = urlparse(self.path).path == "/callback" and q.get("state", [""])[0] == state
                if ok:
                    got["code"], got["error"] = q.get("code", [""])[0], q.get("error", [""])[0]
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.end_headers()
                text = "Mirage is connected to Spotify. You can close this tab." if ok and got.get("code") else \
                    "Mirage didn't get connected. Close this tab and try again from Mirage."
                self.wfile.write(f"<!doctype html><title>Mirage</title><p style='font:18px sans-serif'>{text}</p>".encode())

            def log_message(self, *a):
                pass

        try:
            server = http.server.HTTPServer(("127.0.0.1", 8765), Answer)
        except OSError:
            return "Something else is using port 8765 on this PC, so the login can't finish. Try again in a minute."
        server.timeout = 1

        def wait():
            end = time.time() + 180
            while time.time() < end and "code" not in got:
                server.handle_request()
            server.server_close()
            if not got.get("code"):
                return done("The Spotify login didn't finish. Press Connect Spotify to try again.")
            try:
                self._save(self._post_token({"grant_type": "authorization_code", "code": got["code"],
                                             "redirect_uri": REDIRECT, "client_id": cid, "code_verifier": verifier}))
                done("Connected to Spotify. Mirage now controls it in the background.")
            except ApiError as e:
                done(f"Spotify said no: {e}")
        threading.Thread(target=wait, daemon=True, name="mirage-spotify-login").start()
        self.m.open_link(ACCOUNTS + "/authorize?" + urlencode({
            "client_id": cid, "response_type": "code", "redirect_uri": REDIRECT, "scope": SCOPES, "state": state,
            "code_challenge_method": "S256", "code_challenge": challenge}))
        return "Log in to Spotify in your browser and press Agree. Mirage waits three minutes."

    def _post_token(self, form):
        import json
        import urllib.error
        import urllib.request
        from urllib.parse import urlencode
        req = urllib.request.Request(ACCOUNTS + "/api/token", data=urlencode(form).encode(),
                                     headers={"Content-Type": "application/x-www-form-urlencoded"})
        try:
            with urllib.request.urlopen(req, timeout=15) as r:
                return json.loads(r.read().decode())
        except urllib.error.HTTPError as e:
            raise ApiError(f"login refused ({e.code})") from e
        except Exception as e:
            raise ApiError(str(e)) from e

    def _save(self, tok):
        import json
        old = self._read()
        data = {"access_token": tok["access_token"], "expires_at": time.time() + int(tok.get("expires_in", 3600)) - 60,
                "refresh_token": tok.get("refresh_token") or old.get("refresh_token", "")}
        self._token_file.write_text(json.dumps(data), encoding="utf-8")

    def _read(self):
        import json
        try:
            return json.loads(self._token_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def _access(self):
        tok = self._read()
        if not tok:
            raise ApiError("not connected")
        if time.time() > tok.get("expires_at", 0):
            self._save(self._post_token({"grant_type": "refresh_token", "refresh_token": tok.get("refresh_token", ""),
                                         "client_id": self.client_id()}))
            tok = self._read()
        return tok["access_token"]

    def call(self, method, path, body=None):
        """One Web API call: the answer (dict), or None for an empty one. ApiError when it fails."""
        import json
        import urllib.error
        import urllib.request
        data = json.dumps(body).encode() if body is not None else (b"" if method in ("PUT", "POST") else None)
        req = urllib.request.Request(API + path, data=data, method=method,
                                     headers={"Authorization": "Bearer " + self._access(),
                                              "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                raw = r.read()
                return json.loads(raw.decode()) if raw.strip() else None
        except urllib.error.HTTPError as e:
            if e.code == 401:
                self.disconnect()
                raise ApiError("logged out: press Connect Spotify again") from e
            if e.code == 403:
                raise ApiError("Spotify Premium is needed for that") from e
            if e.code == 404:
                raise ApiError("no Spotify device") from e
            raise ApiError(f"Spotify answered {e.code}") from e
        except ApiError:
            raise
        except Exception as e:
            raise ApiError(str(e)) from e

    # ---- the PC's Spotify ----
    def device(self):
        """The id of this PC's Spotify app; it's started (and tucked away) if it isn't running."""
        import os
        me = os.environ.get("COMPUTERNAME", "").lower()
        for attempt in range(12):
            devices = (self.call("GET", "/me/player/devices") or {}).get("devices", [])
            mine = [d for d in devices if d.get("type") == "Computer" and (d.get("name", "").lower() == me or not me)]
            pick = next((d for d in mine if d.get("is_active")), None) or (mine[0] if mine else None)
            if pick:
                return pick["id"]
            if attempt == 0 and not self.local.running():
                self.m.start("spotify:")
            time.sleep(1)
        raise ApiError("Spotify didn't show up on this PC")

    def play(self, uri):
        body = {"context_uri": uri} if not uri.startswith("spotify:track:") else {"uris": [uri]}
        self.call("PUT", "/me/player/play?device_id=" + self.device(), body)

    def resume(self):
        self.call("PUT", "/me/player/play?device_id=" + self.device())

    def pause(self):
        self.call("PUT", "/me/player/pause")

    def skip(self, forward=True):
        self.call("POST", "/me/player/next" if forward else "/me/player/previous")

    def search(self, what):
        """(uri, title) of the best match: a playlist or album if you said so, else a song. None if nothing."""
        from urllib.parse import quote as q
        kind = "playlist" if re.search(r"\bplaylist\b", what) else "album" if re.search(r"\balbum\b", what) else "track"
        words = re.sub(r"\b(?:playlist|album)\b", "", what).strip() or what
        found = (self.call("GET", f"/search?type={kind}&limit=1&q=" + q(words, safe="")) or {}).get(kind + "s", {})
        item = next((i for i in found.get("items", []) if i), None)
        if not item:
            return None
        who = ", ".join(a.get("name", "") for a in item.get("artists", [])[:2]) if kind != "playlist" else ""
        return item["uri"], item.get("name", words) + (f" by {who}" if who else "")

    def state(self):
        return self.call("GET", "/me/player") or {}

    def shuffle(self):
        on = not self.state().get("shuffle_state", False)
        self.call("PUT", f"/me/player/shuffle?state={'true' if on else 'false'}")
        return on

    def repeat(self):
        on = self.state().get("repeat_state", "off") == "off"
        self.call("PUT", f"/me/player/repeat?state={'context' if on else 'off'}")
        return on

    def volume(self, change):
        st = self.state()
        now = (st.get("device") or {}).get("volume_percent")
        if now is None:
            raise ApiError("no volume")
        self.call("PUT", f"/me/player/volume?volume_percent={max(0, min(100, now + change))}")

    def now_playing(self):
        item = (self.call("GET", "/me/player/currently-playing") or {}).get("item") or {}
        if not item:
            return ""
        return f"{', '.join(a.get('name', '') for a in item.get('artists', [])[:2])} - {item.get('name', '')}".strip(" -")

    def like(self):
        """'liked', 'already' (it's in your Liked Songs), or '' when nothing is playing."""
        item = (self.call("GET", "/me/player/currently-playing") or {}).get("item") or {}
        if not item.get("id"):
            return ""
        if (self.call("GET", "/me/tracks/contains?ids=" + item["id"]) or [False])[0]:
            return "already"
        self.call("PUT", "/me/tracks?ids=" + item["id"])
        return "liked"


class Skill:
    CONTROLS = ("pause", "resume", "next", "previous", "shuffle", "repeat", "like")

    def __init__(self, mirage, player=None, api=None):
        self.m = mirage
        self.p = player or WindowsSpotify(mirage)
        self.api = api or WebApi(mirage, self.p)

    def _playlists(self) -> dict:
        return {str(k).lower(): v for k, v in (self.m.settings.get("playlists") or {}).items()}

    # ---- commands ----
    def claim(self, text):
        named = bool(NAMED.search(text))
        sure = 3 if named else 2
        if WHATS_PLAYING.fullmatch(text):
            return (sure, self.whats_playing) if named or self.p.running() else None
        for pattern, action in ((SHUFFLE, "shuffle"), (REPEAT, "repeat"), (LIKE, "like")):
            if pattern.fullmatch(text):
                return (sure, lambda a=action: self.control(a)) if named or self.p.playing() else None
        if RESUME.fullmatch(text):
            if named or self.p.running():
                return sure, lambda: self.control("resume")
            return None
        if PAUSE.fullmatch(text) and not text.startswith(("stop playtest", "stop play test")):
            return (sure, lambda: self.control("pause")) if named or self.p.playing() else None
        for pattern, action in ((NEXT, "next"), (PREVIOUS, "previous")):
            if pattern.fullmatch(text):
                return (sure, lambda a=action: self.control(a)) if named or self.p.playing() else None
        m = VOLUME.fullmatch(text)
        if m:
            up = (m.group(1) or m.group(2) or m.group(3)) in ("up", "louder")
            return 3, lambda: self._volume(up)
        m = PLAYLIST.fullmatch(text)
        if m:  # a saved playlist, by its name as said ("my mix") or without the "my"/"the" in front
            lists = self._playlists()
            name = next((n for n in (m.group(1), re.sub(r"^(?:my|the) ", "", m.group(1))) if n in lists), None)
            if name:
                return 3, lambda: self.play_saved(name)
        m = PLAY.fullmatch(text)
        if m:
            what = m.group(1).strip()
            if re.search(r"\bon youtube$", what) or re.match(r"test\b", what) or text.startswith("playtest"):
                return None
            on_spotify = re.sub(r"\s+on spotify$", "", what)
            if not on_spotify or NOT_A_SONG.fullmatch(on_spotify):
                return None
            if on_spotify == what and not (self.p.running() or self.p.installed()):
                return None  # no Spotify on this PC: "play ..." stays YouTube's
            return (3 if on_spotify != what else 1), lambda: self.search_and_play(on_spotify)
        return None

    def whats_playing(self):
        song = self._api(self.api.now_playing)
        song = song if song is not None else self.p.now_playing()
        return f"This is {song}." if song else "Nothing's playing on Spotify."

    def _api(self, fn, *args):
        """Do it through Spotify's Web API when connected: its answer, or None to fall back to the old way."""
        if not self.api.connected():
            return None
        try:
            r = fn(*args)
            return True if r is None else r
        except ApiError as e:
            self.m.log(f"Spotify Web API: {e}; using the app instead")
            return None

    def control(self, action):
        """One of CONTROLS. Returns what to say."""
        done = self._api({"resume": self.api.resume, "pause": self.api.pause, "next": lambda: self.api.skip(True),
                          "previous": lambda: self.api.skip(False), "shuffle": self.api.shuffle,
                          "repeat": self.api.repeat, "like": self.api.like}[action])
        if done is not None:
            if action == "shuffle":
                return "Shuffle on." if done is True else "Shuffle off."
            if action == "repeat":
                return "Repeat on." if done is True else "Repeat off."
            if action == "like":
                return {"liked": "Liked.", "already": "It's already in your Liked Songs."}.get(done, "Nothing's playing.")
            return {"resume": "Playing.", "pause": "Paused."}.get(action, "")
        if action == "resume":
            if not self.p.running():
                self.p.open_uri("spotify:")
                if not self.p.running():
                    return "Spotify didn't open."
            if self.p.playing():
                return "It's already playing."
            self.p.media("play")
            return "Playing."
        if not self.p.running():
            return "Spotify isn't open."
        if action == "pause":
            if not self.p.playing():
                return "It's already paused."
            self.p.media("pause")
            return "Paused."
        if action in ("next", "previous"):
            self.p.media(action)
            return ""
        keys = {"shuffle": "ctrl+s", "repeat": "ctrl+r", "like": "alt+shift+b"}[action]
        if not self.p.press(keys):
            return ("I couldn't reach Spotify's window. Click it once and try again." if self.p.running()
                    else "Spotify isn't open.")
        return {"shuffle": "Shuffle switched.", "repeat": "Repeat switched.",
                "like": "Done: I pressed like in Spotify."}[action]

    def _volume(self, up):
        if self._api(self.api.volume, 15 if up else -15) is not None:
            return ""
        for _ in range(5):
            self.p.media("volume up" if up else "volume down")
        return ""

    def play_saved(self, name):
        link = self._playlists().get(name.lower(), "")
        uri = to_uri(link)
        if not uri:
            return (f"The Spotify link saved for {name} doesn't look right. In Spotify: right-click it, Share, "
                    "Copy link, and save it again under Skills, Spotify.")
        if self._api(self.api.play, uri) is not None:
            return f"Playing {name}."
        self.p.open_uri(uri)
        if self.p.press_play_button():
            return f"Playing {name}."
        return f"I opened {name} in Spotify, but couldn't start it. Press play there."

    def search_and_play(self, what):
        hit = self._api(self.api.search, what)
        if hit is True:  # connected, but nothing by that name
            return f"I couldn't find {what} on Spotify."
        if hit and self._api(self.api.play, hit[0]) is not None:
            return f"Playing {hit[1]}."
        self.p.open_uri("spotify:search:" + quote(what, safe=""))
        if self.p.press_play_button():
            return f"Playing {what} on Spotify."
        return f"Here's {what} on Spotify. Press play on the one you want."

    # ---- for the brain ----
    def tools(self):
        saved = ", ".join(sorted(self._playlists())) or "none yet"
        return [("spotify_play", "Play on Spotify: one of the user's saved playlists (" + saved + ") by name, or "
                                 "anything else to search for and play.", {"query": str}),
                ("spotify_control", "Control Spotify. action: " + ", ".join(self.CONTROLS) + ".", {"action": str}),
                ("spotify_now_playing", "What's playing on Spotify right now.", {})]

    def run_tool(self, name, args):
        if name == "spotify_play":
            q = str(args.get("query", "")).strip()
            return self.play_saved(q) if q.lower() in self._playlists() else self.search_and_play(q)
        if name == "spotify_control":
            action = str(args.get("action", "")).strip().lower()
            if action not in self.CONTROLS:
                return f"{action!r} isn't one of: " + ", ".join(self.CONTROLS)
            return self.control(action) or "Done."
        return self.whats_playing()

    # ---- the Skills screen: saved playlists ----
    def page(self, name):
        lists = self._playlists()
        on = self.api.connected()
        return {"title": "Saved playlists",
                "intro": ("Connected: Mirage controls Spotify in the background. " if on else
                          "Not connected: paste your Client ID in the settings, then press Connect Spotify. ")
                         + "Say “mirage, play <name>” to start a playlist. In Spotify: right-click it, Share, Copy link.",
                "actions": [{"id": "disconnect", "label": "Disconnect"} if on else {"id": "connect", "label": "Connect Spotify"}],
                "items": [{"key": k, "title": k, "sub": v} for k, v in sorted(lists.items())],
                "add": {"action": "add", "label": "Add", "fields": [
                    {"key": "name", "label": "Name", "placeholder": "Name, e.g. chill"},
                    {"key": "link", "label": "Spotify link", "placeholder": "https://open.spotify.com/playlist/…"}]},
                "remove_action": "remove"}

    def action(self, name, payload):
        if name == "connect":
            return self.api.start_login(lambda message: self.m.say(message))  # says how the login went
        if name == "disconnect":
            self.api.disconnect()
            return self.page("playlists")
        lists = self._playlists()
        if name == "add":
            title = " ".join(str(payload.get("name", "")).lower().split())[:40]
            link = str(payload.get("link", "")).strip()
            if not title:
                return "Give it a name first."
            if not to_uri(link):
                return "That doesn't look like a Spotify link. In Spotify: right-click a playlist, Share, Copy link."
            lists[title] = link
        elif name == "remove":
            lists.pop(str(payload.get("key", "")).lower(), None)
        self.m.settings.set("playlists", lists)
        return self.page("playlists")
