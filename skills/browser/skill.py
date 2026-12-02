"""
Browser: searches the web, opens sites, plays YouTube, works your tabs (new, next, previous, back, forward, reload,
reopen), and pauses, skips and turns up whatever plays in the browser (the media keys).

"Play <something>" and pause/skip are claimed with 0: only when no other skill wants them, so Spotify gets them first
when it's added (the owner's rule: "Play X: Spotify if installed, otherwise YouTube"). Tabs go to the browser you
used last; no browser open, no tab command.
"""

import re
import sys
from urllib.parse import quote_plus

BROWSERS = ("brave.exe", "chrome.exe", "msedge.exe", "firefox.exe", "opera.exe", "vivaldi.exe")
NAMED = re.compile(r"\bon youtube\b|\bin the browser\b")

SEARCH_YT = re.compile(r"(?:search youtube for|youtube) (.+)|search (?:for )?(.+) on youtube")
SEARCH = re.compile(r"(?:search google for|search for|look up|google|search) (.+)")
ADDRESS = re.compile(r"(?:open|go to) ((?:https?://)?[a-z0-9-]+(?:\.[a-z0-9-]+)+(?:/\S*)?)")
PLAIN_SITE = re.compile(r"(?:https?://)?(?:[a-z0-9-]{1,20}\.){1,3}[a-z]{2,10}/?")  # bbc.co.uk, no path or query
SITE = re.compile(r"(?:open|go to) (?:the )?(.+?) (?:website|site|web site|page)")
PLAY = re.compile(r"(?:play|put on) (.+)")
THING = r"(?: (?:this|the|that))?(?: video| song| track| music)?"
MEDIA = [(re.compile(r"(?:please )?(?:pause(?: it)?|stop the video)" + THING + r"(?: please)?"), "pause"),
         (re.compile(r"(?:please )?(?:resume|unpause|play the video|play it again|continue(?: the| this)? (?:video|song|track|music))" + THING + r"(?: please)?"), "play"),
         (re.compile(r"(?:please )?(?:next|skip)(?: it)?" + THING + r"(?: please)?"), "next"),
         (re.compile(r"(?:please )?(?:previous|(?:go back a|last) (?:video|song|track))" + THING + r"(?: please)?"), "previous"),
         (re.compile(r"(?:please )?(?:(?:turn )?(?:the )?volume up|louder|turn it up|turn up the volume)(?: please)?"), "volume up"),
         (re.compile(r"(?:please )?(?:(?:turn )?(?:the )?volume down|quieter|turn it down|turn down the volume)(?: please)?"), "volume down"),
         (re.compile(r"(?:please )?(?:mute|unmute)(?: it| the sound| the video| the music)?(?: please)?"), "mute")]
TABS = [(re.compile(r"(?:open )?(?:a )?new tab"), "ctrl+t"),
        (re.compile(r"(?:go to (?:the )?)?next tab|switch tab"), "ctrl+tab"),
        (re.compile(r"(?:go to (?:the )?)?previous tab|last tab"), "ctrl+shift+tab"),
        (re.compile(r"(?:re ?open|bring back) (?:the |my )?(?:last |closed |last closed )*tab"), "ctrl+shift+t")]
PAGE = [(re.compile(r"go back(?: a page)?|back a page"), "alt+left"),  # no "tab" said: only while a browser is in front
        (re.compile(r"go forward(?: a page)?"), "alt+right"),
        (re.compile(r"(?:reload|refresh)(?: the| this)?(?: page| tab)?"), "f5")]
ACTIONS = ("pause", "play", "next", "previous", "volume up", "volume down", "mute")


def running_browsers():
    """The browsers with a window open, the one used most recently first (Windows lists windows front to back)."""
    if not sys.platform.startswith("win"):
        return []
    import ctypes
    import os
    from ctypes import wintypes
    u, k = ctypes.windll.user32, ctypes.windll.kernel32
    found = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def each(hwnd, _):
        if u.IsWindowVisible(hwnd) and u.GetWindowTextLengthW(hwnd) > 0:
            pid = wintypes.DWORD()
            u.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            h = k.OpenProcess(0x1000, False, pid.value)
            if h:
                path = ctypes.create_unicode_buffer(520)
                size = wintypes.DWORD(520)
                if k.QueryFullProcessImageNameW(h, 0, path, ctypes.byref(size)):
                    exe = os.path.basename(path.value).lower()
                    if exe in BROWSERS and exe not in found:
                        found.append(exe)
                k.CloseHandle(h)
        return True
    u.EnumWindows(each, 0)
    return found


def front_app():
    """The exe of the window in front, lowercased ("" when it can't be told)."""
    if not sys.platform.startswith("win"):
        return ""
    import ctypes
    import os
    from ctypes import wintypes
    u, k = ctypes.windll.user32, ctypes.windll.kernel32
    pid = wintypes.DWORD()
    u.GetWindowThreadProcessId(u.GetForegroundWindow(), ctypes.byref(pid))
    h = k.OpenProcess(0x1000, False, pid.value)
    if not h:
        return ""
    try:
        path = ctypes.create_unicode_buffer(520)
        size = wintypes.DWORD(520)
        return os.path.basename(path.value).lower() if k.QueryFullProcessImageNameW(h, 0, path, ctypes.byref(size)) else ""
    finally:
        k.CloseHandle(h)


class Skill:
    def __init__(self, mirage, browsers=None, front=None):
        self.m = mirage
        self._browsers = browsers or running_browsers
        self._front = front or front_app

    # ---- commands ----
    def claim(self, text):
        m = SEARCH_YT.fullmatch(text)
        if m:
            words = m.group(1) or m.group(2)
            return 3, lambda: self.youtube(words)
        m = SEARCH.fullmatch(text)
        if m:
            words = m.group(1)
            return 2, lambda: self.search(words)
        m = ADDRESS.fullmatch(text)
        if m:
            address = m.group(1)
            return 2, lambda: self.open_site(address)
        m = SITE.fullmatch(text)
        if m:
            name = m.group(1)
            return 2, lambda: self.search(name)
        for pattern, action in MEDIA:
            if pattern.fullmatch(text):
                return 0, lambda a=action: self.media(a)
        m = PLAY.fullmatch(text)
        if m:
            what = m.group(1).strip()
            if re.search(r"\bspotify\b", what) or re.match(r"test\b", what) or text.startswith("playtest"):
                return None
            on_youtube = re.sub(r"\s+on youtube$", "", what)
            if not on_youtube or on_youtube in ("it", "music", "the music", "the video", "pause"):
                return None
            return (3 if on_youtube != what else 0), lambda: self.youtube(on_youtube)
        for pattern, keys in TABS:
            if pattern.fullmatch(text):
                browsers = self._browsers()
                if browsers:
                    return 2, lambda k=keys, b=browsers[0]: self.tab(b, k)
                return None
        for pattern, keys in PAGE:
            if pattern.fullmatch(text):
                front = self._front()
                if front in BROWSERS:
                    return 2, lambda k=keys, b=front: self.tab(b, k)
                return None
        return None

    def search(self, words):
        self.m.open_link("https://www.google.com/search?q=" + quote_plus(words))
        return f"Searching for {words}."

    def youtube(self, words):
        self.m.open_link("https://www.youtube.com/results?search_query=" + quote_plus(words))
        return f"Here's {words} on YouTube."

    def open_site(self, address):
        self.m.open_link(address if address.startswith(("http://", "https://")) else "https://" + address)
        return f"Opening {address}."

    def media(self, action):
        self.m.media(action)
        return "" if action.startswith("volume") else "Done."

    def tab(self, browser, keys):
        return "" if self.m.press_in(browser, keys) else "I couldn't reach the browser's window."

    # ---- for the brain ----
    def tools(self):
        return [("open_website", "Open a website by its address (like github.com) in the browser.", {"site": str}),
                ("web_search", "Open a Google search in the user's browser for them to read. You don't see the results. Only "
                 "when the user asks to search or look something up on the web; answer questions yourself.", {"query": str}),
                ("play_youtube", "Play a video or song on YouTube (Spotify, when added, has its own tool).", {"query": str}),
                ("media_control", "Media keys for what's playing: " + ", ".join(ACTIONS) + ".", {"action": str})]

    def run_tool(self, name, args):
        if name == "open_website":
            site = str(args.get("site", "")).strip()
            if not re.fullmatch(r"(?:https?://)?[a-z0-9-]+(?:\.[a-z0-9-]+)+(?:/\S*)?", site.lower()):
                return self.search(site)
            # a page that tricks the brain could have it put what it knows about you in an address: a plain site is
            # fine, anything that could carry more is asked about (what you say yourself doesn't come this way)
            if not PLAIN_SITE.fullmatch(site.lower()) and not self.m.confirm(f"Should I open {site[:150]}?"):
                return f"The user said no, so {site[:60]} wasn't opened."
            self.open_site(site)
            return f"Opened {site}."
        if name == "web_search":
            self.search(str(args.get("query", "")))
            return ("The search is open in the user's browser. You can't see the results, so don't say what they are or that "
                    "you found anything: just say the search is open.")
        if name == "play_youtube":
            return self.youtube(str(args.get("query", "")))
        action = str(args.get("action", "")).strip().lower()
        if action not in ACTIONS:
            return f"{action!r} isn't one of: " + ", ".join(ACTIONS)
        self.media(action)
        return "Done."
