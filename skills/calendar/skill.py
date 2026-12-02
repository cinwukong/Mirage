"""
Calendar: timers (named, listed, cancelled, and kept through a restart), reminders at a time or on a weekday
("friday at 3"), and the to-do list. Everything is kept inside Mirage, in this skill's settings.

A timer or reminder rings through Mirage's alarm: two beeps, a notification, and Mirage says it.
"""

import re
import threading
from datetime import datetime, timedelta

MISSED_TIMER = timedelta(hours=1)  # a timer that ended longer ago than this while Mirage was closed is dropped quietly
DAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
TODO = r"(?:to ?do|to-do|todo)"

# ---- spoken numbers, durations and times ----
NUM_WORDS = {"zero": 0, "a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7,
             "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14,
             "fifteen": 15, "sixteen": 16, "seventeen": 17, "eighteen": 18, "nineteen": 19, "twenty": 20,
             "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90}
ONES = {"zero": 0, "oh": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
        "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15,
        "sixteen": 16, "seventeen": 17, "eighteen": 18, "nineteen": 19}
TENS = {"twenty": 20, "thirty": 30, "forty": 40, "fifty": 50}
UNIT = r"(?:hours?|minutes?|mins?|seconds?|secs?)"


def parse_duration(text):
    """'five minutes', 'one hour and thirty minutes', 'two and a half minutes', '90 seconds' -> seconds."""
    tokens = text.replace("-", " ").split()
    seconds = 0.0
    for i, tok in enumerate(tokens):
        if not re.fullmatch(UNIT, tok):
            continue
        unit = 3600 if tok.startswith("h") else 60 if tok.startswith("m") else 1
        j, n, found = i - 1, 0.0, False
        while j >= 0:
            w = tokens[j]
            if w in ("a", "an") and j - 1 >= 0 and tokens[j - 1] == "half":
                n += 0.5  # "half an hour"
                found = True
                j -= 1  # and "half": the loop steps past it
            elif w == "half":
                n += 0.5
                found = True
                if j - 1 >= 0 and tokens[j - 1] in ("a", "an"):
                    j -= 1
                if j - 1 >= 0 and tokens[j - 1] == "and":
                    j -= 1
            elif w.isdigit():
                n += int(w)
                found = True
            elif w in NUM_WORDS:
                n += NUM_WORDS[w]
                found = True
            else:
                break
            j -= 1
        seconds += (n if found else 0) * unit
    return int(seconds)


def describe_duration(s):
    parts = []
    for name, size in (("hour", 3600), ("minute", 60), ("second", 1)):
        if s >= size:
            n, s = divmod(s, size)
            parts.append(f"{n} {name}{'s' if n != 1 else ''}")
    return " and ".join(parts) or "0 seconds"


def _read_number(tokens, i):
    if i >= len(tokens):
        return None, i
    t = tokens[i]
    if t.isdigit():
        return int(t), i + 1
    if t in TENS:
        v = TENS[t]
        if i + 1 < len(tokens) and tokens[i + 1] in ONES and 0 < ONES[tokens[i + 1]] < 10:
            return v + ONES[tokens[i + 1]], i + 2
        return v, i + 1
    if t in ONES:
        return ONES[t], i + 1
    return None, i


def normalize(text):
    t = " " + text.lower().replace("p.m.", "pm").replace("a.m.", "am") + " "
    t = t.replace("o'clock", " ").replace("oclock", " ")
    t = re.sub(r"(\d)(am|pm)\b", r"\1 \2", t)
    t = re.sub(r"\b(\d{1,2})[:.](\d{2})\b", r"\1 \2", t)
    t = re.sub(r"[,!?]", " ", t)
    t = re.sub(r"(?<!\bat )(?<!\d )\b(\d{1,2}(?: \d{2})? (?:am|pm))\b", r"at \1", t)  # "for 5 pm" is "at 5 pm"
    return re.sub(r"\s+", " ", t).strip()


def parse_clock(t):
    """'at five pm', 'at 17 30', 'at nine thirty', 'at noon' -> (hour, minute, has_ampm, phrase) or None."""
    m = re.search(r"\bat (noon|midday|midnight)\b", t)
    if m:
        return (0 if m.group(1) == "midnight" else 12), 0, True, m.group(0)
    tokens = t.split()
    for i, tok in enumerate(tokens):
        if tok != "at":
            continue
        h, j = _read_number(tokens, i + 1)
        if h is None or h > 23:
            continue
        mi = 0
        if j < len(tokens) and (tokens[j] in TENS or tokens[j] in ("ten", "fifteen", "five") or tokens[j].isdigit()):
            mm, k = _read_number(tokens, j)
            if mm is not None and mm < 60:
                mi, j = mm, k
        elif j < len(tokens) and tokens[j] == "oh":
            mm, k = _read_number(tokens, j + 1)
            if mm is not None and mm < 10:
                mi, j = mm, k
        ampm = None
        if j < len(tokens) and tokens[j] in ("am", "pm"):
            ampm = tokens[j]
            j += 1
        if ampm == "pm" and h < 12:
            h += 12
        if ampm == "am" and h == 12:
            h = 0
        return h, mi, ampm is not None, " ".join(tokens[i:j])
    return None


def parse_when(text, now):
    """'in 20 minutes', 'at 5 pm', 'tomorrow at nine', 'friday at 3', 'on monday' -> (datetime or None, the rest)."""
    t = normalize(text)
    tidy = lambda s: re.sub(r"\s+", " ", s).strip()
    m = re.search(rf"\bin ((?:[\w-]+ ){{1,5}}?{UNIT})\b(?: and ((?:[\w-]+ ){{1,3}}?(?:minutes?|mins?|seconds?)))?", t)
    if m:
        secs = parse_duration(m.group(0))
        if secs > 0:
            return now + timedelta(seconds=secs), tidy(t[:m.start()] + " " + t[m.end():])
    day, rest = None, t
    wd = re.search(r"\b(?:on |next |this )?(" + "|".join(DAYS) + r")\b", t)
    if wd:
        ahead = (DAYS.index(wd.group(1)) - now.weekday()) % 7
        day = now.date() + timedelta(days=ahead)
        rest = rest.replace(wd.group(0), " ", 1)
    elif re.search(r"\btomorrow\b", t):
        day = now.date() + timedelta(days=1)
        rest = re.sub(r"\btomorrow\b", " ", rest, count=1)
    clock = parse_clock(rest)
    if clock:
        h, mi, has_ampm, phrase = clock
        rest = rest.replace(phrase, " ", 1)
        if day is None:
            when = datetime(now.year, now.month, now.day, h, mi)
            if not has_ampm and h < 12 and when <= now:
                pm = when + timedelta(hours=12)  # "at 5" means the next 5 o'clock still ahead
                when = pm if pm > now else when + timedelta(days=1)
            if when <= now:
                when += timedelta(days=1)
            return when, tidy(rest)
        if not has_ampm and 1 <= h <= 7:
            h += 12  # "friday at 3" is the afternoon
        when = datetime(day.year, day.month, day.day, h, mi)
    elif day is not None:
        when = datetime(day.year, day.month, day.day, 9, 0)  # a day without a time: the morning
    else:
        return None, t
    if when <= now:
        when += timedelta(days=7)  # "on monday" said on a Monday after the time: next week's
    return when, tidy(rest)


def say_time(dt, now):
    if dt.date() == now.date():
        return f"at {dt:%H:%M}"
    if dt.date() == now.date() + timedelta(days=1):
        return f"tomorrow at {dt:%H:%M}"
    if dt.date() < now.date() + timedelta(days=7):
        return f"on {dt:%A} at {dt:%H:%M}"
    return f"on {dt:%A} {dt.day} {dt:%B} at {dt:%H:%M}"


def upper_first(s):
    return s[:1].upper() + s[1:]


# ---- what it answers to ----
TIMER_SET = re.compile(r"\b(?:set|start) (?:a |an |the )?(?:(.+?) )?timer\b|\btimer for\b|^remind me in [\w\s-]+$|"
                       r"^(?:[\w-]+ )+(?:minute|second|hour) timer$")
TIMER_NAME = re.compile(r"\b(?:for|called|named) (?:the |my )?([a-z][a-z ]*?)$")
TIMER_LEFT = re.compile(r"\bhow (?:long|much time)(?: is| do i have)? left\b|\btime left\b|\bwhat timers\b|"
                        r"\b(?:list|read) (?:my |the )?timers\b|^(?:my )?timers$")
TIMER_CANCEL = re.compile(r"^(?:cancel|stop|delete|remove|clear|end|turn off) (all (?:of )?(?:the |my )?|the |my )?"
                          r"(?:(.+?) )?timer(s)?$")
REMIND_LIST = re.compile(r"\b(?:what are|list|read|tell me) (?:all )?my reminders\b|\bdo i have any reminders\b")
REMIND_CLEAR = re.compile(r"\b(?:cancel|clear|delete|remove) (?:all )?(?:of )?my reminders\b")
REMIND_DROP = re.compile(r"^(?:cancel|delete|remove) (?:the |my )?reminder (?:to|about|for|that) (.+)$")
REMIND_DROP_ONE = re.compile(r"^(?:cancel|delete|remove) (?:the |my )?(?:last |latest )?reminder$")
REMIND_ADD = re.compile(r"^(?:please )?(?:remind me|(?:set|add|make|create) (?:a |an )?reminder)\b")
REMIND_WORDS = re.compile(r"^(?:please )?(?:set|add|make|create) (?:a |an )?reminder(?: for| at)?")
TIMER_REMIND = re.compile(r"^remind me in [\w\s-]+$")  # "remind me in 5 minutes": nothing to remind of, so a timer
STOP_WORDS = {"it", "that", "this", "them", "those", "these", "the", "a", "an", "my", "off", "item", "one"}
TODO_ADD = re.compile(rf"^(?:add|put) (.+?) (?:to|on) (?:my |the )?{TODO}(?: list)?$")
TODO_LIST = re.compile(rf"\b(?:what'?s|what is|read|show me|tell me|go through) (?:on )?(?:my|the) {TODO}|^(?:my )?{TODO}(?: list)?$")
TODO_DONE = re.compile(rf"^(?:mark|check off|tick off|cross off|complete) (.+?)(?: as done| as complete| off)?"
                       rf"(?: on my {TODO} list)?$")
TODO_DID = re.compile(r"^i(?:'ve| have)? (?:finished|did|completed|done) (.+)$")
TODO_DROP = re.compile(rf"^(?:remove|delete|take) (.+?) (?:from|off) (?:my |the )?{TODO}(?: list)?$")
TODO_CLEAR = re.compile(rf"^(?:clear|empty|wipe|delete) (?:my |the )?{TODO}(?: list)?$")


class Skill:
    def __init__(self, mirage, now=None, ticker=True):
        self.m = mirage
        self.now = now or datetime.now
        self.lock = threading.RLock()
        self._stop = threading.Event()
        self._move_in()
        self._missed = self._closed_meanwhile()
        self._thread = threading.Thread(target=self._loop, daemon=True, name="mirage-calendar") if ticker else None
        if self._thread:
            self._thread.start()

    def _said(self, words):
        """words with the capitals you used (Mirage 3.10 and newer know them)."""
        return self.m.said(words) if hasattr(self.m, "said") else words

    # ---- kept in the skill's settings ----
    def _get(self, key):
        return list(self.m.settings.get(key) or [])

    def _put(self, key, items):
        self.m.settings.set(key, items)

    def _new_id(self):
        ids = [x["id"] for k in ("timers", "reminders") for x in self._get(k) if isinstance(x.get("id"), int)]
        return max(ids + [0]) + 1

    def _move_in(self):
        """To-dos and reminders from before 3.7.0 (Mirage copies them into old_todos and old_reminders once)."""
        with self.lock:
            old = self.m.settings.get("old_todos")
            if old:
                todos = self._get("todos")
                self._put("todos", todos + [t for t in old if isinstance(t, str) and t not in todos])
                self._put("old_todos", [])
            old = self.m.settings.get("old_reminders")
            if old:
                items = self._get("reminders")
                for r in old:
                    try:
                        when = datetime.fromisoformat(str(r["when"])).isoformat(timespec="seconds")
                        items.append({"id": self._new_id() + len(items), "when": when, "text": str(r["text"])})
                    except Exception:
                        continue
                self._put("reminders", sorted(items, key=lambda r: r["when"]))
                self._put("old_reminders", [])

    def _closed_meanwhile(self):
        """Timers that ended while Mirage was closed: the recent ones ring once, older ones are dropped."""
        now, missed = self.now(), []
        with self.lock:
            timers = self._get("timers")
            just = now - timedelta(seconds=5)  # ended a moment ago (the skill was just reloaded): it rings as usual
            for x in timers:
                ends = datetime.fromisoformat(x["ends"])
                if ends <= just and now - ends <= MISSED_TIMER:
                    missed.append(f"Your {self._name(x)}timer ended while I was closed.")
            self._put("timers", [x for x in timers if datetime.fromisoformat(x["ends"]) > just])
        return missed

    # ---- ringing ----
    def _loop(self):
        while not self._stop.wait(1):
            try:
                self.tick()
            except Exception as e:
                self.m.log(f"Calendar: {e}")

    def tick(self):
        if self._stop.is_set():
            return  # reloaded: the new one rings from here
        now, ring = self.now(), self._missed
        self._missed = []
        with self.lock:
            timers, reminders = self._get("timers"), self._get("reminders")
            due_t = [x for x in timers if datetime.fromisoformat(x["ends"]) <= now]
            due_r = [r for r in reminders if datetime.fromisoformat(r["when"]) <= now]
            if due_t:
                self._put("timers", [x for x in timers if x not in due_t])
            if due_r:
                self._put("reminders", [r for r in reminders if r not in due_r])
        for x in sorted(due_t, key=lambda x: x["ends"]):
            ring.append(f"Your {self._name(x)}timer is done.")
        ring += [f"Reminder: {r['text']}" for r in due_r]
        for text in ring:
            self.m.alarm(text)

    def stop(self):
        self._stop.set()
        if self._thread and self._thread is not threading.current_thread():
            self._thread.join(3)  # it may be ringing right now

    # ---- commands ----
    def claim(self, text):
        if TIMER_LEFT.search(text):
            return 2, self.time_left
        m = TIMER_CANCEL.match(text)
        if m:
            return 2, lambda: self.cancel_timer(m.group(2) or "", every=bool(m.group(1) and m.group(1).startswith("all")) or bool(m.group(3)))
        reminder = REMIND_ADD.match(text) and not TIMER_REMIND.match(text)
        if TIMER_SET.search(text) and not reminder and not re.search(r"\bremind me in .+ (?:to|that|about) ", text):
            return 2, lambda: self.timer_from_words(text)
        if REMIND_LIST.search(text):
            return 2, self.list_reminders
        if REMIND_CLEAR.search(text):
            return 2, self.clear_reminders
        m = REMIND_DROP.match(text)
        if m:
            return 2, lambda: self.drop_reminder(m.group(1))
        if REMIND_DROP_ONE.match(text):
            return 2, self.drop_only_reminder
        if REMIND_ADD.match(text):
            return 2, lambda: self.remind_from_words(text)
        if TODO_CLEAR.match(text):
            return 2, self.clear_todos
        m = TODO_ADD.match(text)
        if m:
            return 2, lambda: self.add_todo(self._said(m.group(1)))
        if TODO_LIST.search(text):
            return 2, self.list_todos
        m = TODO_DROP.match(text)
        if m:
            return 2, lambda: self.drop_todo(m.group(1))
        m = TODO_DONE.match(text)
        if m and (self._find_todo(m.group(1)) or re.match(rf"^(?:check|tick|cross) off\b|.*\b{TODO}\b", text)):
            return 2, lambda: self.complete_todo(m.group(1))
        m = TODO_DID.match(text)
        if m and self._find_todo(m.group(1)):
            return 2, lambda: self.complete_todo(m.group(1))
        return None

    # ---- timers ----
    @staticmethod
    def _name(x):
        return f"{x['label']} " if x.get("label") else ""

    def timer_from_words(self, text):
        secs = parse_duration(text)
        label = ""
        m = TIMER_SET.search(text)
        if m and m.group(1) and not re.search(rf"\d|\b{UNIT}\b|\b(?:minute|hour|second)\b", m.group(1)):
            label = m.group(1)
        m = TIMER_NAME.search(text)
        if m and not re.search(rf"\b{UNIT}\b", m.group(1)):
            label = m.group(1)
        label = re.sub(r"^(?:a|an|the|my) ", "", label).strip()
        if secs <= 0:
            def answer(reply):
                s = parse_duration(reply)
                return self.set_timer(s, label) if s > 0 else "I didn't catch how long, so there's no timer."
            return self.m.ask("How long should the timer be?", answer)
        return self.set_timer(secs, label)

    def set_timer(self, secs, label=""):
        secs = max(1, min(int(secs), 7 * 24 * 3600))
        label = " ".join(str(label or "").split())[:40]
        with self.lock:
            timers = self._get("timers")
            timers.append({"id": self._new_id(), "label": label, "secs": secs,
                           "ends": (self.now() + timedelta(seconds=secs)).isoformat(timespec="seconds")})
            self._put("timers", sorted(timers, key=lambda x: x["ends"]))
        return f"{upper_first(label + ' timer') if label else 'Timer'} set for {describe_duration(secs)}."

    def _left(self, x):
        return describe_duration(max(0, int((datetime.fromisoformat(x["ends"]) - self.now()).total_seconds())))

    def time_left(self):
        timers = self._get("timers")
        if not timers:
            return "You have no timers running."
        return " ".join(f"Your {self._name(x)}timer has {self._left(x)} left." for x in timers)

    def cancel_timer(self, label="", every=False):
        label = re.sub(r"^(?:the|my) ", "", " ".join(str(label or "").split()))
        with self.lock:
            timers = self._get("timers")
            if not timers:
                return "You have no timers running."
            if every:
                self._put("timers", [])
                return f"Cancelled {len(timers)} timer{'s' if len(timers) != 1 else ''}."
            hits = [x for x in timers if label and label in x.get("label", "")] if label else timers
            if not hits:
                return f"I couldn't find a {label} timer."
            if len(hits) > 1:
                names = [x.get("label") or f"the {describe_duration(x['secs'])} one" for x in hits]
                return self.m.ask("Which one: " + " or ".join(names) + "?",
                                  lambda reply: self._cancel_by_answer(reply, hits))
            self._put("timers", [x for x in timers if x["id"] != hits[0]["id"]])
        x = hits[0]
        return f"Cancelled the {x['label']} timer." if x.get("label") else "Cancelled your timer."

    def _cancel_by_answer(self, reply, hits):
        words = set(re.findall(r"[a-z0-9]+", reply.lower()))
        pick = [x for x in hits if x.get("label") and set(x["label"].split()) & words] or \
               [x for x in hits if str(x["secs"] // 60) in words or describe_duration(x["secs"]).split()[0] in words]
        if len(pick) != 1:
            return "I didn't catch which, so they're all still running."
        with self.lock:
            self._put("timers", [x for x in self._get("timers") if x["id"] != pick[0]["id"]])
        x = pick[0]
        return f"Cancelled the {x['label']} timer." if x.get("label") else "Cancelled your timer."

    # ---- reminders ----
    def _what(self, rest, typed=""):
        what = re.sub(r"^.*?\bremind me\b\s*", "", rest)
        what = re.sub(r"^(?:to|that|about|of)\s+", "", what).strip() or "your reminder"
        i = typed.lower().find(what)
        what = typed[i:i + len(what)] if i >= 0 else self._said(what)  # with your capitals
        return re.sub(r"\bmy\b", "your", what, flags=re.I)

    def remind_from_words(self, text):
        text = REMIND_WORDS.sub("remind me", text)  # "set a reminder for 5 pm to …"
        when, rest = parse_when(text, self.now())
        what = self._what(rest)
        if when is None:
            def answer(reply):
                w, _ = parse_when("remind me " + reply, self.now())
                return self.add_reminder(w, what) if w else "I couldn't tell when, so I didn't set it."
            return self.m.ask("When should I remind you?", answer)
        return self.add_reminder(when, what)

    def add_reminder(self, when, what):
        with self.lock:
            items = self._get("reminders")
            items.append({"id": self._new_id(), "when": when.isoformat(timespec="seconds"), "text": what.strip()[:200]})
            self._put("reminders", sorted(items, key=lambda r: r["when"]))
        return f"Okay, I'll remind you {say_time(when, self.now())}."

    def list_reminders(self):
        items = self._get("reminders")
        if not items:
            return "You have no reminders."
        now = self.now()
        return "Your reminders: " + "; ".join(f"{r['text']} {say_time(datetime.fromisoformat(r['when']), now)}"
                                              for r in items[:6]) + "."

    def clear_reminders(self):
        with self.lock:
            n = len(self._get("reminders"))
            self._put("reminders", [])
        return f"Cleared {n} reminder{'s' if n != 1 else ''}." if n else "You had no reminders."

    def drop_only_reminder(self):
        with self.lock:
            items = self._get("reminders")
            if not items:
                return "You have no reminders."
            if len(items) > 1:
                return f"Which one? Say for example: cancel the reminder to {items[0]['text']}."
            self._put("reminders", [])
        return f"Cancelled the reminder to {items[0]['text']}."

    def drop_reminder(self, words):
        words = re.sub(r"\bmy\b", "your", words.strip())
        with self.lock:
            items = self._get("reminders")
            hit = next((r for r in items if words in r["text"].lower() or r["text"].lower() in words), None)
            if not hit:
                return "I couldn't find that reminder."
            self._put("reminders", [r for r in items if r["id"] != hit["id"]])
        return f"Cancelled the reminder to {hit['text']}."

    # ---- the to-do list ----
    def _find_todo(self, words):
        """The to-do these words mean: the same, the words inside it, or all its key words. "it" alone means none."""
        words = " ".join(words.lower().split())
        keys = set(re.findall(r"[a-z0-9']+", words)) - STOP_WORDS
        if not keys:
            return None
        todos = self._get("todos")
        for test in (lambda t: t.lower() == words, lambda t: re.search(rf"\b{re.escape(words)}\b", t.lower()),
                     lambda t: keys <= set(re.findall(r"[a-z0-9']+", t.lower()))):
            hit = next((t for t in todos if test(t)), None)
            if hit:
                return hit
        return None

    def add_todo(self, item):
        item = " ".join(str(item).split())[:200]
        with self.lock:
            todos = self._get("todos")
            if item and item not in todos:
                self._put("todos", todos + [item])
        return f"Added {item} to your to-do list."

    def list_todos(self):
        items = self._get("todos")
        if not items:
            return "Your to-do list is empty."
        more = f", and {len(items) - 5} more" if len(items) > 5 else ""
        return f"You have {len(items)} thing{'s' if len(items) != 1 else ''} to do: " + "; ".join(items[:5]) + more + "."

    def complete_todo(self, words):
        with self.lock:
            hit = self._find_todo(words)
            if not hit:
                return "I couldn't find that on your to-do list."
            self._put("todos", [t for t in self._get("todos") if t != hit])
        return f"Nice. Checked off {hit}."

    def drop_todo(self, words):
        with self.lock:
            hit = self._find_todo(words)
            if not hit:
                return "I couldn't find that on your to-do list."
            self._put("todos", [t for t in self._get("todos") if t != hit])
        return f"Removed {hit}."

    def clear_todos(self):
        with self.lock:
            self._put("todos", [])
        return "Cleared your to-do list."

    # ---- its pages on the Skills page ----
    def page(self, name):
        now = self.now()
        if name == "todos":
            return {"title": "To-do list", "intro": "Say “mirage, add … to my to-do list”. Remove an item when it's done.",
                    "items": [{"key": t, "title": t} for t in self._get("todos")],
                    "add": {"action": "add_todo", "label": "Add", "fields": [{"key": "text", "label": "To-do", "placeholder": "Buy milk"}]},
                    "remove_action": "remove_todo"}
        rows = [(x["ends"], {"key": f"t{x['id']}", "title": upper_first(f"{x['label']} timer" if x.get("label") else "Timer"),
                             "sub": "Ends " + say_time(datetime.fromisoformat(x["ends"]), now)}) for x in self._get("timers")]
        rows += [(r["when"], {"key": f"r{r['id']}", "title": r["text"][:1].upper() + r["text"][1:],
                              "sub": upper_first(say_time(datetime.fromisoformat(r["when"]), now))}) for r in self._get("reminders")]
        return {"title": "Reminders and timers",
                "intro": "Say “mirage, remind me friday at 3 to call mom” or “set a pasta timer for 10 minutes”.",
                "items": [row for _, row in sorted(rows, key=lambda r: r[0])],
                "add": {"action": "add_reminder", "label": "Add reminder",
                        "fields": [{"key": "text", "label": "When and what", "placeholder": "friday at 3 to call mom"}]},
                "remove_action": "remove_reminder"}

    def action(self, name, payload):
        payload = payload if isinstance(payload, dict) else {}
        if name == "add_todo":
            if str(payload.get("text", "")).strip():
                self.add_todo(payload["text"])
            return self.page("todos")
        if name == "remove_todo":
            with self.lock:
                self._put("todos", [t for t in self._get("todos") if t != payload.get("key")])
            return self.page("todos")
        if name == "add_reminder":
            text = str(payload.get("text", "")).strip()
            when, rest = parse_when("remind me " + text, self.now())
            if when is None:
                return "Add a time, like “in 20 minutes to stretch” or “friday at 3 to call mom”."
            self.add_reminder(when, self._what(rest, " ".join(text.split())))
            return self.page("reminders")
        if name == "remove_reminder":
            key = str(payload.get("key", ""))
            with self.lock:
                for kind, prefix in (("timers", "t"), ("reminders", "r")):
                    self._put(kind, [x for x in self._get(kind) if f"{prefix}{x['id']}" != key])
            return self.page("reminders")
        return None

    # ---- for the brain ----
    def tools(self):
        return [("set_timer", "Start a countdown timer. seconds: how long. label: a name like 'pasta', or ''.",
                 {"seconds": str, "label": str}),
                ("cancel_timer", "Cancel a running timer by its label, or '' for the only one.", {"label": str}),
                ("set_reminder", "Set a reminder. when: local time as YYYY-MM-DDTHH:MM, or words like 'friday at 3'.",
                 {"when": str, "text": str}),
                ("list_reminders", "List upcoming reminders and running timers.", {}),
                ("add_todo", "Add an item to the user's to-do list.", {"item": str}),
                ("list_todos", "List the user's to-do items.", {}),
                ("complete_todo", "Check off a to-do item, matched by its words.", {"item": str})]

    def run_tool(self, name, args):
        args = args if isinstance(args, dict) else {}
        if name == "set_timer":
            try:
                secs = int(float(str(args.get("seconds", "0"))))
            except ValueError:
                secs = parse_duration(str(args.get("seconds", "")))
            return self.set_timer(secs, args.get("label", "")) if secs > 0 else "How long? Give seconds, like 300."
        if name == "cancel_timer":
            return self.cancel_timer(str(args.get("label", "")))
        if name == "set_reminder":
            raw, text = str(args.get("when", "")).strip(), str(args.get("text", "")).strip() or "your reminder"
            try:
                when = datetime.fromisoformat(raw)
            except ValueError:
                when, _ = parse_when("remind me " + raw, self.now())
            if when is None:
                return f"I couldn't tell when {raw!r} is. Use YYYY-MM-DDTHH:MM or words like 'friday at 3'."
            return self.add_reminder(when.replace(tzinfo=None), text)
        if name == "list_reminders":
            return self.list_reminders() + ("" if not self._get("timers") else " " + self.time_left())
        if name == "add_todo":
            return self.add_todo(args.get("item", ""))
        if name == "list_todos":
            return "; ".join(self._get("todos")) or "The to-do list is empty."
        if name == "complete_todo":
            return self.complete_todo(str(args.get("item", "")))
        return None
