"""
Replies said while the brain is still writing them: each finished sentence goes to the voice, and the line in the
conversation grows with it.

A brain gets a Reply to feed (commands.think makes one) and returns what finish() gives: Spoken, the whole reply, so whoever
asked knows it has been said already. A reply you stop keeps what was said and ends there.
"""

import re

# not the end of a sentence: titles, initials, "e.g."
ABBREVIATION = re.compile(r"(?:\b(?:mr|mrs|ms|dr|prof|st|vs|approx|no|fig|e\.g|i\.e|jr|sr)|\b[A-Za-z])\.$", re.I)
END = re.compile(r"[.!?…]+[\"”’')\]]*(?=\s)|\n+")
LONG = 220  # letters without an end: cut at a comma, so a long list doesn't wait


class Spoken(str):
    """A whole reply that has been said (and shown) already."""


class Sentences:
    """Text as it arrives, handed on in whole sentences. What's thought (<think>) or code (```) isn't handed on."""
    def __init__(self):
        self.buf = ""

    def _clean(self):
        """The part of the buffer that may be said, or None while a thought or code block is still open."""
        self.buf = re.sub(r"<think>.*?</think>", " ", self.buf, flags=re.S)
        for mark in ("<think>", "```"):
            i = self.buf.find(mark)
            if i >= 0 and (mark != "```" or self.buf.count("```") % 2):
                return self.buf[:i]
        self.buf = re.sub(r"```.*?```", " ", self.buf, flags=re.S)
        for n in range(min(7, len(self.buf)), 0, -1):  # "<thi" may become <think>, "``" a code block
            if "<think>".startswith(self.buf[-n:]) or (set(self.buf[-n:]) == {"`"} and n < 3):
                return self.buf[:-n]
        return self.buf

    def feed(self, text) -> list:
        self.buf += text
        ready, out = self._clean(), []
        start = 0
        for m in END.finditer(ready):
            piece = ready[start:m.end()]
            if ABBREVIATION.search(piece.rstrip()) and not m.group(0).startswith("\n"):
                continue
            if piece.strip():
                out.append(piece.strip())
            start = m.end()
        rest = ready[start:]
        if len(rest) > LONG:
            cut = max(rest.rfind(", ", 40, LONG), rest.rfind("; ", 40, LONG))
            cut = cut if cut > 0 else rest.rfind(" ", 40, LONG)
            if cut > 0:
                out.append(rest[:cut + 1].strip())
                start += cut + 1
        self.buf = self.buf[start:] if start else self.buf
        return out

    def flush(self) -> list:
        """The rest, at the end of a message. A thought or code block that never closed is dropped."""
        rest = re.sub(r"<think>.*|```.*", " ", re.sub(r"<think>.*?</think>|```.*?```", " ", self.buf, flags=re.S), flags=re.S)
        self.buf = ""
        return [rest.strip()] if rest.strip() else []


class Reply:
    """One reply on its way out. Feed it text; it says each sentence and tells the page."""
    def __init__(self, engine, speakable):
        self.e, self.speakable = engine, speakable  # speakable: takes markdown off a sentence
        self.sentences, self.parts = Sentences(), []
        self.n = engine._cmd_n

    def feed(self, text):
        for s in self.sentences.feed(text or ""):
            self._part(s)

    def restart(self):
        """The brain starts this message over (it crashed): what it had written but not finished is dropped."""
        self.sentences = Sentences()

    def flush(self):
        """A message is complete (a tool may follow): what's left of it is a sentence too."""
        for s in self.sentences.flush():
            self._part(s)

    def _part(self, sentence):
        if self.e.cancelled():
            return
        sentence = self.speakable(sentence)
        if not sentence:
            return
        self.parts.append(sentence)
        self.e.emit("reply_part", (self.n, " ".join(self.parts)))
        self.e.voice.say_part(sentence)

    def finish(self, whole=""):
        """The reply as it was said: Spoken. When nothing was, whole is returned as it is, to be said as usual."""
        self.flush()
        if not self.parts:
            return "" if self.e.cancelled() else whole
        return Spoken(" ".join(self.parts) + (" …" if self.e.cancelled() else ""))
