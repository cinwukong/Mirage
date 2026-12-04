"""
Screen control: windows ("switch to Chrome", "snap this left", side by side, other screen, "what's open"), typing,
screenshots (Pictures\\Mirage), locking the PC, closing windows and tabs, and looking at the screen.

Everything goes through helpers.pc, which is Mirage's own safety-checked code (pc.py): Esc stops it, password boxes
are never typed into, and Mirage asks before anything that sends, deletes or buys. While this skill is on, the brain
may also use the mouse and keyboard (its tools are Mirage's own, offered only when this skill is added and on), and a
faint purple glow shows at the screen's edges while Mirage looks or acts.
"""

import re

THAT = r"(?:it|this|that|this window|that window|the window|this one)"
SIDE_BY_SIDE = re.compile(r"(?:put |place |show )?(?:me )?(.+?) and (.+?) (?:side by side|next to each other)")
WHATS_OPEN = re.compile(r"what(?:'s| is| apps are| windows are| programs are) (?:open|running)(?: right now| now)?|"
                        r"what do i have open|(?:list|show me) (?:my |the |all )?(?:open )?windows")
DESKTOP = re.compile(r"(?:minimi[sz]e|hide) (?:all|everything|all windows|all the windows|all my windows)|"
                     r"show (?:me )?(?:the |my )?desktop|go to (?:the )?desktop")
SNAP = re.compile(r"(?:snap|move|put|send|drag|throw) (?:(.+?) )?(?:to |on |over to )?(?:the )?(left|right)"
                  r"(?: side| half)?(?: of (?:the |my )?screen)?")
OTHER_SCREEN = re.compile(r"(?:move|put|send|throw|drag) (.+?) to (?:the |my )?(?:other|second|next|main|left|right|"
                          r"first|primary)? ?(?:screen|monitor|display)")
MINIMIZE = re.compile(r"(?:minimi[sz]e|hide) (.+)")
MAXIMIZE = re.compile(r"(?:maximi[sz]e|make (.+?) (?:full ?screen|bigger|big)) ?(.*)")
SWITCH = re.compile(r"(?:switch|swap|change|go back|jump|go|flip) (?:over |back )?to (.+)|(?:focus|focus on|"
                    r"restore|unminimi[sz]e) (.+)")  # ("bring up X" is App opening's)
CLOSE_NAMED = re.compile(r"close (.+)")
CLOSE_THIS = re.compile(r"close (?:this |the |that )?(window|app|program|tab)|close it")
PLEASE = r"(?:(?:please|can you|could you|will you) )*"
AFTER = r"(?: (?:please|now|for me))*"
TYPE = re.compile(r"type (.+)")
NOT_TYPING = re.compile(r"type (?:\d+|one|two|[abo]|ab) (?:diabetes|diabetic|blood)\b.*|"  # a question about something
                        r"type .+ (?:what is (?:that|it)|what'?s that|what does (?:that|it) mean)")
SCREENSHOT = re.compile(PLEASE + r"(?:take|grab|save|make) (?:me )?(?:a |another )?screen ?shot"
                        r"(?: of (?:this|that|the|my)(?: whole)?(?: (?:screen|window|page|app))?)?" + AFTER + "|screen ?shot")
LOCK = re.compile(PLEASE + r"lock (?:the |my |this )?(?:computer|pc|screen|laptop)" + AFTER)
LOOK = re.compile(r".*(?:\b(?:what'?s|what is) on (?:my|the) screen\b|\blook at (?:my|the|this) screen\b|"
                  r"\bwhat am i looking at\b|\b(?:read|check|see) (?:my|the) screen\b).*")


class Skill:
    def __init__(self, mirage):
        self.m = mirage

    def _open(self, name):
        return bool(self.m.pc("find", name=name))

    def _window(self, action, name):
        return lambda: self.m.pc("window", how=action, name=name)

    def claim(self, text):
        if LOOK.fullmatch(text):
            return 2, lambda: self.m.pc("look", question=text)
        if SCREENSHOT.fullmatch(text):
            return 2, lambda: self.m.pc("screenshot")
        if LOCK.fullmatch(text):
            return 2, lambda: self.m.pc("lock")
        m = CLOSE_THIS.fullmatch(text)
        if m:
            tab = (m.group(1) or "") == "tab"
            return 2, lambda: self.m.pc("close", tab=tab)
        m = TYPE.fullmatch(text)
        if m and not NOT_TYPING.fullmatch(text):
            words = m.group(1)
            return 2, lambda: self.m.pc("type", text=words)
        return self._windows(text)

    def _windows(self, text):
        """Window commands. A window that isn't open is left alone, so the command goes to opening it or the brain."""
        m = SIDE_BY_SIDE.fullmatch(text)
        if m:
            a, b = m.group(1), m.group(2)
            return 2, lambda: self.m.pc("side_by_side", a=a, b=b)
        if WHATS_OPEN.fullmatch(text):
            return 2, lambda: self.m.pc("list")
        if DESKTOP.fullmatch(text):
            return 2, lambda: self.m.pc("desktop")
        m = SNAP.fullmatch(text)
        if m:
            name = "" if (m.group(1) or "") in ("to", "on", "over", "it over") or re.fullmatch(THAT, m.group(1) or "") \
                else m.group(1) or ""
            if not name or self._open(name):
                return 2, self._window(m.group(2), name)
            return None
        m = OTHER_SCREEN.fullmatch(text)
        if m and (re.fullmatch(THAT, m.group(1)) or self._open(m.group(1))):
            name = "" if re.fullmatch(THAT, m.group(1)) else m.group(1)
            return 2, self._window("other screen", name)
        m = MINIMIZE.fullmatch(text)
        if m and self._open(m.group(1)):
            return 2, self._window("minimize", m.group(1))
        m = MAXIMIZE.fullmatch(text)
        if m:
            name = m.group(1) or m.group(2) or ""
            if not name or re.fullmatch(THAT, name) or self._open(name):
                return 2, self._window("maximize", "" if re.fullmatch(THAT, name or "it") else name)
        m = SWITCH.fullmatch(text)
        if m:
            name = m.group(1) or m.group(2)
            if not re.fullmatch(THAT, name) and self._open(name):
                return 2, self._window("switch", name)
        m = CLOSE_NAMED.fullmatch(text)
        if m and self._open(m.group(1)):
            return 2, self._window("close", m.group(1))
        return None
