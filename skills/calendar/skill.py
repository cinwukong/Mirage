"""
Calendar: timers (named, listed, cancelled, and kept through a restart), reminders at a time, on a weekday ("friday at 3")
or again and again ("every monday at 8"), snooze, and the to-do list. Everything is kept inside Mirage, in this skill's
settings.

A timer or reminder rings through Mirage's alarm: two beeps, a notification, and Mirage says it. Timers (and "in 20
minutes") count real time; reminders keep the clock time you said, also when the clocks change.
"""

import calendar
import re
import threading
import time
from datetime import datetime, timedelta

MISSED_TIMER = 3600  # seconds: a timer that ended longer ago than this while Mirage was closed is dropped quietly
LATE = timedelta(minutes=5)  # a reminder this late was missed (Mirage was closed, or the PC asleep): it says so
RANG_TIME = 300      # seconds you can snooze what rang
SNOOZE = 600         # seconds, when you don't say how long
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
    text = re.sub(r"\b(\w+) (hour|minute)s? and a half\b", r"\1 and a half \2s", text.replace("-", " "))
    tokens = text.split()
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
        sure = ampm is not None or bool(re.fullmatch(r"0\d", tokens[i + 1]))  # "at 03:00" is the morning
        return h, mi, sure, " ".join(tokens[i:j])
    return None


def tidy(s):
    return re.sub(r"\s+", " ", s).strip()


def parse_in(text):
    """'in 20 minutes' -> (seconds, the rest) or None."""
    t = normalize(text)
    m = re.search(rf"\bin ((?:[\w-]+ ){{1,5}}?{UNIT})\b(?: and ((?:[\w-]+ ){{1,3}}?(?:minutes?|mins?|seconds?)))?", t)
    secs = parse_duration(m.group(0)) if m else 0
    return (secs, tidy(t[:m.start()] + " " + t[m.end():])) if secs > 0 else None


def parse_when(text, now):
    """'at 5 pm', 'tomorrow at nine', 'friday at 3', 'on monday', 'in 20 minutes' -> (datetime or None, the rest)."""
    t = normalize(text)
    soon = parse_in(t)
    if soon:
        return now + timedelta(seconds=soon[0]), soon[1]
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


# ---- repeats: {"unit": "day", "n": 3}, {"unit": "week", "n": 1, "days": [0, 3]} or {"unit": "month", "n": 1, "day": 15} ----
CANT_REPEAT = ("I can repeat a reminder every day, on weekdays, on days of the week, every few days or weeks, or on a day of "
               "the month.")
ONES_TH = ("first", "second", "third", "fourth", "fifth", "sixth", "seventh", "eighth", "ninth", "tenth", "eleventh", "twelfth",
           "thirteenth", "fourteenth", "fifteenth", "sixteenth", "seventeenth", "eighteenth", "nineteenth", "twentieth")
NTH = {w: i + 1 for i, w in enumerate(ONES_TH)} | {"thirtieth": 30, "last": 31, "thirty first": 31} | \
      {f"twenty {w}": 21 + i for i, w in enumerate(ONES_TH[:9])}
_DAY = "(?:" + "|".join(DAYS) + ")"
_DAYS = rf"{_DAY}s?(?:(?: and| or)? (?:(?:every|each|on) )?{_DAY}s?)*"
_NTH = r"(?:\d{1,2}(?:st|nd|rd|th)?|" + "|".join(sorted(NTH, key=len, reverse=True)) + ")"
_PART = r"(?: (?P<part>morning|afternoon|evening|night))?"
_EVERY = r"(?:every|each)"
PARTS = {"morning": 9, "afternoon": 14, "evening": 19, "night": 21}
REPEATS = [(kind, re.compile(p)) for kind, p in (
    ("never", rf"\b{_EVERY} (?:(?!{_DAY})[\w-]+ )?(?:minutes?|mins?|hours?|years?|quarters?|seconds)\b"),
    ("never", rf"\b(?:on )?(?:the )?(?:{_NTH}) (?:{_DAY}|weekday|weekend|week) (?:of|in) (?:{_EVERY}|the) month\b"),
    ("never", rf"(?<=remind me )(?:once|twice|[\w-]+ times) (?:a|per|{_EVERY}) (?:day|week|month|hour)\b"),
    ("day", rf"\b{_EVERY} (?:single )?(?:day(?: in the (?P<part2>morning|afternoon|evening))?|(?P<part>morning|afternoon|evening|night))\b"),
    ("day", r"\b(?:daily|everyday)\b"),
    ("weekday", rf"\b(?:{_EVERY} (?:week ?day|work ?day)|(?:on |all )?weekdays){_PART}\b"),
    ("weekend", rf"\b(?:{_EVERY} weekend|(?:on |all )?weekends){_PART}\b"),
    ("n", rf"\b{_EVERY} (?P<n>[\w-]+) (?P<unit>day|week|month)s?(?: on (?:the )?(?:(?P<days>{_DAYS})|(?P<nth>{_NTH})))?{_PART}\b"),
    ("week", rf"\b{_EVERY} (?P<n>other|second|third|fourth|2nd|3rd|4th) (?P<days>{_DAY}s?){_PART}\b"),
    ("week", rf"\b{_EVERY} (?P<days>{_DAYS}){_PART}\b"),
    ("week", rf"\b(?:on )?(?P<days>{_DAY}s(?:(?: and)? {_DAY}s?)*){_PART}\b"),
    ("week", rf"\b(?:{_EVERY} week|weekly)(?: on (?P<days>{_DAYS}))?{_PART}\b"),
    ("month", rf"\b(?:on )?(?:the )?(?P<nth>{_NTH})(?: day)? (?:of|in) {_EVERY} month\b"),
    ("month", rf"\b(?:{_EVERY} month|monthly)(?: on (?:the )?(?P<nth>{_NTH})(?: day)?)?\b"),
    ("month", rf"\b{_EVERY} (?P<nth>\d{{1,2}}(?:st|nd|rd|th))(?: of the month)?\b"),
)]
START = re.compile(rf"\b(?:starting|beginning|from)(?: on)?(?: next)? (today|tomorrow|{_DAY})\b")


def _nth(word):
    word = (word or "").replace("-", " ")
    m = re.match(r"\d+", word)
    n = int(m.group(0)) if m else NTH.get(word, 0)
    return n if 1 <= n <= 31 else None


def _count(word):
    word = (word or "1").replace("-", " ")
    n = {"other": 2, "second": 2, "third": 3, "fourth": 4, "2nd": 2, "3rd": 3, "4th": 4}.get(word) or NUM_WORDS.get(word) or (int(word) if word.isdigit() else 0)
    return n if 1 <= n <= 365 else None


def parse_every(text):
    """The repeat in words like 'remind me every monday at 8 to ...': (rule, the rest, part of the day) or None when there
    isn't one. The rule is None when it's a repeat this can't do. A repeat is said before what to remind you of, or at the
    end: "remind me friday to write the weekly report" has none."""
    t = normalize(text.replace("'s", "s") if re.search(r"day's\b", text) else text)
    t = re.sub(rf"\b(?:(?:{_EVERY}|from|on) )?mondays? (?:to|through|thru|until|till) fridays?\b", "every weekday", t)
    what = re.search(r" (?:to|that|about) ", t)
    head = what.start() if what else len(t)
    for kind, p in REPEATS:
        for m in p.finditer(t):
            after = t[m.end():].strip()
            if m.end() > head and after and not re.match(r"(?:at|starting|beginning|from|in the (?:morning|afternoon|evening))\b", after):
                continue
            g = m.groupdict()
            if kind == "never":
                return None, t, ""
            rule = {"day": {"unit": "day", "n": 1}, "weekday": {"unit": "week", "n": 1, "days": [0, 1, 2, 3, 4]},
                    "weekend": {"unit": "week", "n": 1, "days": [5, 6]}}.get(kind)
            if rule is None:
                n = _count(g.get("n"))
                unit = g.get("unit") or kind
                if n is None:
                    continue
                rule = {"unit": unit, "n": n}
                if unit == "week":
                    rule["days"] = sorted({DAYS.index(d) for d in re.findall(_DAY, g.get("days") or "")})
                elif unit == "month":
                    rule["day"] = _nth(g.get("nth"))
                    if g.get("days") or g.get("nth") and not rule["day"]:
                        return None, t, ""
                elif g.get("days") or g.get("nth"):
                    return None, t, ""
            rest = tidy(t[:m.start()] + " " + t[m.end():])
            part = g.get("part") or g.get("part2") or ""
            return rule, rest, part
    return None


def first_time(rule, start, hour, minute, now):
    """The first time from start (a date) that's still ahead. Fills in what wasn't said: the weekday, the day of the month."""
    if rule["unit"] == "month":
        rule["day"] = rule.get("day") or start.day
        y, mo = start.year, start.month
        for _ in range(14):
            d = datetime(y, mo, min(rule["day"], calendar.monthrange(y, mo)[1]), hour, minute)
            if d > now and d.date() >= start:
                return d
            y, mo = (y, mo + 1) if mo < 12 else (y + 1, 1)
    if rule["unit"] == "week":
        rule["days"] = rule.get("days") or [start.weekday()]
    d = datetime(start.year, start.month, start.day, hour, minute)
    while d <= now or (rule["unit"] == "week" and d.weekday() not in rule["days"]):
        d += timedelta(days=1)
    return d


def next_time(rule, when):
    n = max(1, int(rule.get("n", 1)))
    if rule["unit"] == "month":
        months = when.year * 12 + when.month - 1 + n
        y, mo = months // 12, months % 12 + 1
        return when.replace(year=y, month=mo, day=min(int(rule["day"]), calendar.monthrange(y, mo)[1]))
    if rule["unit"] == "day":
        return when + timedelta(days=n)
    if not rule.get("days"):
        return when + timedelta(days=7 * n)
    monday = when.date() - timedelta(days=when.weekday())
    d = when
    while True:
        d += timedelta(days=1)
        if d.weekday() in rule["days"] and (d.date() - monday).days // 7 % n == 0:
            return d


def say_every(rule):
    n = rule.get("n", 1)
    if rule["unit"] == "day":
        return "every day" if n == 1 else f"every {n} days"
    if rule["unit"] == "month":
        d = rule["day"]
        if d == 31:
            return "on the last day of every month" if n == 1 else f"every {n} months on the last day"
        th = "th" if 10 < d < 14 else {1: "st", 2: "nd", 3: "rd"}.get(d % 10, "th")
        return f"every {'month' if n == 1 else f'{n} months'} on the {d}{th}"
    if rule["days"] == [0, 1, 2, 3, 4] and n == 1:
        return "every weekday"
    names = [DAYS[d].capitalize() for d in rule["days"]]
    days = " and ".join([", ".join(names[:-1]), names[-1]] if len(names) > 1 else names)
    return f"every {days}" if n == 1 else f"every {n} weeks on {days}"


def say_day(dt, now):
    ahead = (dt.date() - now.date()).days
    return "today" if ahead == 0 else "tomorrow" if ahead == 1 else "yesterday" if ahead == -1 else \
        f"on {dt:%A}" if -7 < ahead < 7 else f"on {dt:%A} {dt.day} {dt:%B}"


def short_time(dt, now):
    """For the Home page: 'Today 17:00', 'Monday 08:00'."""
    return f"{upper_first(re.sub('^on ', '', say_day(dt, now)))} {dt:%H:%M}"


def say_time(dt, now):
    if dt.date() == now.date():
        return f"at {dt:%H:%M}"
    if dt.date() < now.date():
        return f"{say_day(dt, now)} at {dt:%H:%M}"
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
_OFTEN = r"(?:(daily|weekly|monthly|repeating|recurring) )?"
REMIND_ADD = re.compile(rf"^(?:please )?(?:remind me|(?:set|add|make|create) (?:a |an |my )?{_OFTEN}reminder)\b")
REMIND_WORDS = re.compile(rf"^(?:please )?(?:set|add|make|create) (?:a |an |my )?{_OFTEN}reminder(?: for| at)?")
# when first: "every monday at 8 remind me to ..."
REMIND_AFTER = re.compile(rf"^(?:please )?((?:every|each|daily|weekly|monthly|weekdays|weekends|on|at|in|tomorrow|next|this|{_DAY}s?)\b"
                          r".{0,60}?),? (?:please )?remind me (.+)$")
REMIND_STOP = re.compile(r"^(?:please )?(?:stop|quit) reminding me (?:to|about|that|of) (.+)$")
REMIND_SKIP = re.compile(r"^(?:please )?skip (?:the |my )?(?:next )?reminder (?:to|about|for|that) (.+)$")
REMIND_NAMED = re.compile(r"^(?:cancel|delete|remove|skip) (?:the |my )?(.+?) reminder$")
JUST_ONCE = re.compile(rf"\b(?:(?:just |only )?(?:this (?:time|one|week|month|{_DAY})|(?:the )?next(?: one| time)?|once|today|tomorrow|the first))\b")
ALL_OF_IT = re.compile(r"\b(?:every ?(?:time|one|day|week|month)?|all(?: of (?:them|it))?|(?:the )?(?:whole )?series|forever|for good|"
                       r"always|both|completely)\b")
SNOOZE_IT = re.compile(r"^(?:please )?(?:(?:hit |press )?snooze\b(.*)|"
                       r"remind me again((?: (?:in|at|on|next|tomorrow)\b(?:(?! to ).)*)?))$")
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
    def __init__(self, mirage, now=None, ticker=True, clock=None, local=None):
        self.m = mirage
        # real time (seconds) and the clock on the wall: they part when the clocks change
        self.clock = clock or ((lambda: now().timestamp()) if now else time.time)
        self.local = local or datetime.fromtimestamp
        self.now = now or (lambda: self.local(self.clock()))
        self.lock = threading.RLock()
        self._stop = threading.Event()
        self._day = self.now().date()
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
        if key != "todos":
            self._tell_home()

    def _tell_home(self):
        tell = getattr(self.m, "home_changed", None)  # (Mirage 3.13 and newer)
        if tell:
            tell()

    @staticmethod
    def _end(x):
        """When a timer ends, in real time. (Before 1.1.0 it was kept as the clock time.)"""
        return float(x["end"]) if "end" in x else datetime.fromisoformat(x["ends"]).timestamp()

    def _due(self, r):
        return float(r["at"]) <= self.clock() if "at" in r else datetime.fromisoformat(r["when"]) <= self.now()

    def _new_id(self):
        ids = [x["id"] for k in ("timers", "reminders", "rang") for x in self._get(k) if isinstance(x.get("id"), int)]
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
        now, missed = self.clock(), []
        with self.lock:
            timers = self._get("timers")
            just = now - 5  # ended a moment ago (the skill was just reloaded): it rings as usual
            for x in timers:
                if self._end(x) <= just and now - self._end(x) <= MISSED_TIMER:
                    missed.append(f"Your {self._name(x)}timer ended while I was closed.")
            self._put("timers", [x for x in timers if self._end(x) > just])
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
        ring, self._missed = self._missed, []
        with self.lock:
            now, t = self.now(), self.clock()
            timers, reminders, rang = self._get("timers"), self._get("reminders"), self._get("rang")
            due_t = sorted([x for x in timers if self._end(x) <= t], key=self._end)
            due_r = [r for r in reminders if self._due(r)]
            fresh = [x for x in rang if abs(t - x["rang"]) < RANG_TIME]
            for x in due_t:
                ring.append(f"Your {self._name(x)}timer is done.")
                fresh.append({"id": x["id"], "kind": "timer", "label": x.get("label", ""), "secs": x["secs"], "rang": t})
            for r in due_r:
                ring.append(self._reminder_text(r, now))
                fresh.append({"id": r["id"], "kind": "reminder", "text": r["text"], "rang": t}
                             | ({"every": r["every"]} if r.get("every") else {}))
            if due_t:
                self._put("timers", [x for x in timers if x not in due_t])
            if due_r:
                self._put("reminders", self._sorted([r for r in reminders if r not in due_r]
                                                    + [self._gone_on(r, now) for r in due_r if r.get("every")]))
            if fresh != rang:
                self._put("rang", fresh)
            if now.date() != self._day:  # "Tomorrow" is "Today" now
                self._day = now.date()
                self._tell_home()
        for text in ring:
            self.m.alarm(text)

    @staticmethod
    def _sorted(reminders):
        return sorted(reminders, key=lambda r: r["when"])

    @staticmethod
    def _gone_on(r, now):
        """A repeating reminder, moved to its next time that's ahead."""
        when = datetime.fromisoformat(r["when"])
        while when <= now:
            when = next_time(r["every"], when)
        return dict(r, when=when.isoformat(timespec="seconds"))

    def _reminder_text(self, r, now):
        when = datetime.fromisoformat(r["when"])
        while r.get("every"):  # several were missed: it's said once, as the last of them
            later = next_time(r["every"], when)
            if later > now:
                break
            when = later
        if (timedelta(seconds=self.clock() - r["at"]) if "at" in r else now - when) <= LATE:
            return f"Reminder: {r['text']}"
        return f"Reminder, missed {say_time(when, now)}: {r['text']}"

    def stop(self):
        self._stop.set()
        if self._thread and self._thread is not threading.current_thread():
            self._thread.join(3)  # it may be ringing right now

    # ---- commands ----
    def claim(self, text):
        m = SNOOZE_IT.match(text)
        if m:
            return 2, lambda: self.snooze_from_words(m.group(1) or m.group(2) or "")
        m = REMIND_AFTER.match(text)
        if m and (parse_every("remind me " + m.group(1)) or parse_when("remind me " + m.group(1), self.now())[0]):
            text = f"remind me {m.group(1)} {m.group(2)}"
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
        for pattern, which in ((REMIND_STOP, "all"), (REMIND_SKIP, "once")):
            m = pattern.match(text)
            if m and self._find_reminders(m.group(1)):
                return 2, lambda: self.drop_reminder(m.group(1), which)
        if REMIND_DROP_ONE.match(text):
            return 2, self.drop_only_reminder
        m = REMIND_NAMED.match(text)
        if m and self._find_reminders(m.group(1)):
            return 2, lambda: self.drop_reminder(m.group(1), "once" if text.startswith("skip") else "")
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
            self._add_timer(secs, label)
        return f"{upper_first(label + ' timer') if label else 'Timer'} set for {describe_duration(secs)}."

    def _add_timer(self, secs, label, end=None):
        end = end or self.clock() + secs
        timers = self._get("timers") + [{"id": self._new_id(), "label": label, "secs": secs, "end": end,
                                         "ends": self.local(end).isoformat(timespec="seconds")}]  # (for Calendar 1.0)
        self._put("timers", sorted(timers, key=self._end))

    def _left(self, x):
        return describe_duration(max(0, round(self._end(x) - self.clock())))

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
        what = re.sub(r"^(?:again\s+)?(?:to|that|about|of)\s+", "", what).strip() or "your reminder"
        i = typed.lower().find(what)
        what = typed[i:i + len(what)] if i >= 0 else self._said(what)  # with your capitals
        return re.sub(r"\bmy\b", "your", what, flags=re.I)

    def remind_from_words(self, text):
        m = REMIND_WORDS.match(text)
        often = (m.group(1) or "") if m else ""
        ask_often = often in ("repeating", "recurring")
        text = REMIND_WORDS.sub("remind me" + (f" {often}" if often and not ask_often else ""), text)  # "set a reminder for 5 pm to …"
        got = self._plan(text)
        if isinstance(got, str):
            return got
        if got is None or (ask_often and not got["every"]):
            what = self._what(parse_when(text, self.now())[1])

            def answer(reply):
                again = self._plan("remind me " + reply)
                if isinstance(again, str):
                    return again
                if ask_often and not (again and again["every"]):
                    return "I couldn't tell how often, so I didn't set it."
                return self._set(again, what) if again else "I couldn't tell when, so I didn't set it."
            return self.m.ask("How often, and at what time?" if ask_often else "When should I remind you?", answer)
        return self._set(got, self._what(got["rest"]))

    def _plan(self, text, start=None):
        """When "remind me ..." means: {"when", "every", "at", "rest"}, None when it doesn't say, or what's wrong with it."""
        now = self.now()
        rep = parse_every(text)
        if rep is None:
            soon = parse_in(text)
            if soon:
                at = self.clock() + soon[0]
                return {"when": self.local(at), "every": None, "at": at, "rest": soon[1]}
            when, rest = parse_when(text, now)
            return {"when": when, "every": None, "at": None, "rest": rest} if when else None
        rule, rest, part = rep
        if rule is None:
            return CANT_REPEAT
        m = START.search(rest)
        if m:
            rest = tidy(rest[:m.start()] + " " + rest[m.end():])
            ahead = {"today": 0, "tomorrow": 1}.get(m.group(1))
            ahead = (DAYS.index(m.group(1)) - now.weekday()) % 7 if ahead is None else ahead
            start = now.date() + timedelta(days=ahead)
        m = re.search(r"\bin the (morning|afternoon|evening)\b", rest)
        if m and not part:
            part, rest = m.group(1), tidy(rest[:m.start()] + " " + rest[m.end():])
        clock = parse_clock(rest)
        if clock:
            h, mi, sure, phrase = clock
            rest = tidy(rest.replace(phrase, " ", 1))
            if not sure and part in ("afternoon", "evening", "night") and h <= 12:
                h = (0 if part == "night" else 12) if h == 12 else h + 12
            elif not sure and not part and 1 <= h <= 5:
                h += 12  # "every friday at 3" is the afternoon
        else:
            h, mi = PARTS.get(part, 9), 0
        if rest.startswith("remind me and "):
            return "I can only take one time for a reminder. Say it once for each time."
        when = first_time(rule, start or now.date(), h, mi, now)
        return {"when": when, "every": rule, "at": None, "rest": rest}

    def _set(self, plan, what):
        return self.add_reminder(plan["when"], what, plan["every"], plan["at"])

    def add_reminder(self, when, what, every=None, at=None, **more):
        r = {"id": 0, "when": when.isoformat(timespec="seconds"), "text": what.strip()[:200], **more}
        if every:
            r["every"] = every
        if at is not None:
            r["at"] = at  # "in 20 minutes" is real time
        with self.lock:
            r["id"] = self._new_id()
            self._put("reminders", self._sorted(self._get("reminders") + [r]))
        if every:
            return f"Okay, I'll remind you {say_every(every)} at {when:%H:%M}, starting {say_day(when, self.now())}."
        return f"Okay, I'll remind you {say_time(when, self.now())}."

    def list_reminders(self):
        items = self._get("reminders")
        if not items:
            return "You have no reminders."
        now = self.now()
        return "Your reminders: " + "; ".join(
            f"{r['text']} " + (f"{say_every(r['every'])} at {r['when'][11:16]}" if r.get("every")
                               else say_time(datetime.fromisoformat(r["when"]), now)) for r in items[:6]) + "."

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
            if len({r["text"] for r in items}) > 1:
                return f"Which one? Say for example: cancel the reminder to {items[0]['text']}."
        return self._drop(items, "")

    def _find_reminders(self, words):
        """The reminders these words mean: the first that fits, and its other times (a snoozed one, a repeat)."""
        words = re.sub(r"\bmy\b", "your", tidy(words.lower()))
        keys = set(re.findall(r"[a-z0-9']+", words)) - STOP_WORDS
        items = self._get("reminders")
        for test in (lambda x: words in x or x in words, lambda x: keys and keys <= set(re.findall(r"[a-z0-9']+", x))):
            hit = next((r for r in items if test(r["text"].lower())), None)
            if hit:
                return [r for r in items if r["text"] == hit["text"]]
        return []

    def drop_reminder(self, words, which=""):
        hits = self._find_reminders(words)
        if not which:  # "... this time", "... every time"
            for name, p in (("once", JUST_ONCE), ("all", ALL_OF_IT)):
                m = re.search(p.pattern + "$", words.strip())
                if m and (not hits or words.strip() not in hits[0]["text"].lower()):
                    short = words.strip()[:m.start()].strip()
                    hits, which = self._find_reminders(short) if short else hits, name
                    break
        if not hits:
            return "I couldn't find that reminder."
        return self._drop(hits, which)

    def _drop(self, hits, which):
        """Cancel these (one reminder, with its snoozed time and its repeats): once, all, or ask."""
        series = [r for r in hits if r.get("every")]
        if not series:
            with self.lock:
                gone = {r["id"] for r in hits[:1]}
                self._put("reminders", [r for r in self._get("reminders") if r["id"] not in gone])
            return f"Cancelled the reminder to {hits[0]['text']}."
        if which:
            return self._drop_some(hits, which)
        one = hits[0]
        question = f"Just the next time, {say_time(datetime.fromisoformat(one['when']), self.now())}, or every time?"
        return self.m.ask(question, self._dropped_by_answer(hits))

    def _dropped_by_answer(self, hits):
        def answer(reply):
            which = "once" if JUST_ONCE.search(reply) else "all" if ALL_OF_IT.search(reply) else ""
            if re.search(r"\b(?:neither|none|keep|not|don't|dont)\b", reply) or not which and re.search(r"\bno\b", reply):
                return "Okay, I kept it."
            return self._drop_some(hits, which) if which else "I didn't catch which, so I kept it."
        return answer

    def _drop_some(self, hits, which):
        ids, now = {r["id"] for r in hits}, self.now()
        with self.lock:
            items = self._get("reminders")
            hits = [r for r in items if r["id"] in ids]
            if not hits:
                return "That one's gone already."
            if which == "all":
                self._put("reminders", [r for r in items if r["id"] not in ids])
                return f"Okay, I won't remind you to {hits[0]['text']} any more."
            one = hits[0]  # the soonest
            kept = [r for r in items if r["id"] != one["id"]]
            if one.get("every"):
                when = datetime.fromisoformat(one["when"])
                skipped, one = f"Okay, not {say_day(when, now)}.", dict(one, when=next_time(one["every"], when).isoformat(timespec="seconds"))
                kept.append(one)
            else:
                skipped = "Okay, not this time."
            self._put("reminders", self._sorted(kept))
        series = next((r for r in [one] + hits if r.get("every")), None)
        return skipped + (f" The next one is {say_time(datetime.fromisoformat(series['when']), now)}." if series else "")

    # ---- what rang, and snooze ----
    def _rang(self):
        t = self.clock()
        return [x for x in self._get("rang") if abs(t - x["rang"]) < RANG_TIME]

    @staticmethod
    def _what_rang(x):
        return f"{x['label']} timer".strip() if x["kind"] == "timer" else x["text"]

    def snooze_from_words(self, words):
        rang = self._rang()
        if not rang:
            return "Nothing has rung in the last few minutes."
        words = re.sub(r"^ ?(?=(?:at|on|next|tomorrow)\b)", "until ", normalize(words))
        secs, until = SNOOZE, None
        m = re.search(r"\b(?:until|till) (.+)$", words)
        if m:
            words, when = words[:m.start()], m.group(1)
            when = "at " + when if re.match(r"\d", when) or when.split()[0] in ONES else when
            until = parse_when("remind me " + when, self.now())[0]
            if until is None:
                return "I didn't catch how long. Say for example: snooze 20 minutes."
        else:
            m = re.search(rf"(?:\bfor |\bin )?((?:(?!for\b|in\b)[\w-]+ )*?){UNIT}\b.*$", words)
            said = parse_duration(m.group(0)) if m else 0
            if m:
                words = words[:m.start()]
                secs = said or SNOOZE
        keys = set(re.findall(r"[a-z0-9']+", words)) - STOP_WORDS - {"for", "in", "please", "again", "me", "timer", "reminder", "alarm", "to"}
        if keys & {"all", "everything", "both"}:
            pick = rang
        elif keys:
            pick = [x for x in rang if keys <= set(re.findall(r"[a-z0-9']+", self._what_rang(x).lower()))][-1:] or rang[-1:]
        else:
            pick = rang[-1:]
        return self.snooze(pick, max(60, min(secs, 24 * 3600)), until)

    def snooze(self, pick, secs=SNOOZE, until=None):
        now, reply = self.now(), ""
        with self.lock:
            here = [x["id"] for x in self._get("rang")]
            pick = [x for x in pick if x["id"] in here]
            if not pick:
                return "That one's gone already."
            self._put("rang", [x for x in self._get("rang") if x["id"] not in [p["id"] for p in pick]])
            for x in pick:
                end = self.clock() + secs
                if x["kind"] == "timer":
                    left = max(1, round((until - now).total_seconds())) if until else secs
                    self._add_timer(left, x.get("label", ""))
                elif until:
                    self.add_reminder(until, x["text"], snoozed=True)
                else:
                    self.add_reminder(self.local(end), x["text"], at=end, snoozed=True, secs=secs)
                how = say_time(until, now) if until else f"in {describe_duration(secs)}"
                reply = f"Okay, your {self._name(x)}timer rings again {how}." if x["kind"] == "timer" else f"Okay, I'll remind you again {how}."
        return reply if len(pick) == 1 else f"Okay, {len(pick)} of them again {how}."

    # ---- the strip on the Home page (Mirage 3.13 and newer) ----
    def home(self):
        """What just rang, up to three timers (and snoozed reminders), and the next reminder."""
        with self.lock:
            now, items = self.now(), []
            for x in self._rang():
                title = upper_first(self._what_rang(x)) + (" is done" if x["kind"] == "timer" else "")
                items.append({"key": f"g{x['id']}", "icon": "bell", "title": title, "rang": True,
                              "sub": upper_first(say_every(x["every"])) if x.get("every") else "Just now",
                              "buttons": [{"action": "home_snooze", "label": f"Snooze {SNOOZE // 60} min", "style": "primary"},
                                          {"action": "home_done", "label": "Done"}]})
            runs = [(self._end(x), {"key": f"t{x['id']}", "title": upper_first(f"{x.get('label', '')} timer".strip()),
                                    "ends": self._end(x), "secs": x["secs"], "cancel": "home_cancel"}) for x in self._get("timers")]
            reminders = self._get("reminders")
            runs += [(r["at"], {"key": f"r{r['id']}", "title": upper_first(r["text"]), "sub": "Snoozed", "ends": r["at"],
                                "secs": r["secs"], "cancel": "home_cancel"}) for r in reminders if "at" in r and r.get("secs")]
            runs.sort(key=lambda x: x[0])
            items += [x for _, x in runs[:3]]
            r = next((r for r in reminders if not ("at" in r and r.get("secs"))), None)
            if r:
                sub = short_time(datetime.fromisoformat(r["when"]), now)
                row = {"key": f"r{r['id']}", "icon": "repeat" if r.get("every") else "bell", "title": upper_first(r["text"]),
                       "sub": f"{sub}, {say_every(r['every'])}" if r.get("every") else sub}
                if r.get("every"):
                    row["ask"] = {"title": f"Cancel “{upper_first(r['text'])}”?", "choices": [
                        {"action": "home_skip", "label": "Just this time"},
                        {"action": "home_cancel", "label": "Every time", "style": "danger"}]}
                else:
                    row["cancel"] = "home_cancel"
                items.append(row)
            more = len(runs) - 3
        return {"items": items} | ({"more": {"label": f"{more} more timer{'s' if more > 1 else ''}", "page": "reminders"}} if more > 0 else {})

    def _home_action(self, name, key):
        key = str(key or "")
        with self.lock:
            rang = [x for x in self._rang() if f"g{x['id']}" == key]
            if name == "home_snooze":
                return self.snooze(rang)
            if name == "home_done":
                self._put("rang", [x for x in self._get("rang") if x not in rang])
            if name == "home_cancel":
                for kind, prefix in (("timers", "t"), ("reminders", "r")):
                    self._put(kind, [x for x in self._get(kind) if f"{prefix}{x['id']}" != key])
            if name == "home_skip":
                return self._drop_some([r for r in self._get("reminders") if f"r{r['id']}" == key], "once")
        return None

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
        rows = [(self.local(self._end(x)).isoformat(), {
            "key": f"t{x['id']}", "title": upper_first(f"{x['label']} timer" if x.get("label") else "Timer"),
            "sub": "Ends " + say_time(self.local(self._end(x)), now)}) for x in self._get("timers")]
        rows += [(r["when"], {"key": f"r{r['id']}", "title": upper_first(r["text"]),
                              "sub": upper_first(say_time(datetime.fromisoformat(r["when"]), now))
                              + (f", {say_every(r['every'])}" if r.get("every") else ", snoozed" if r.get("snoozed") else "")})
                 for r in self._get("reminders")]
        return {"title": "Reminders and timers",
                "intro": "Say “mirage, remind me every monday at 8 to take out the bins” or “set a pasta timer for 10 minutes”.",
                "items": [row for _, row in sorted(rows, key=lambda r: r[0])],
                "add": {"action": "add_reminder", "label": "Add reminder",
                        "fields": [{"key": "text", "label": "When and what", "placeholder": "friday at 3 to call mom"}]},
                "remove_action": "remove_reminder"}

    def action(self, name, payload):
        payload = payload if isinstance(payload, dict) else {}
        if name.startswith("home_"):
            return self._home_action(name, payload.get("key"))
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
            got = self._plan("remind me " + text)
            if isinstance(got, str):
                return got
            if got is None:
                return "Add a time, like “in 20 minutes to stretch” or “every monday at 8 to take out the bins”."
            self._set(got, self._what(got["rest"], " ".join(text.split())))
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
                ("set_reminder", "Set a reminder. when: local time as YYYY-MM-DDTHH:MM, or words like 'friday at 3'. "
                 "every: how it repeats, like 'every monday', 'every weekday', 'every 3 days', 'every month on the 15th', or '' "
                 "for once.", {"when": str, "text": str, "every": str}),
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
            every = str(args.get("every") or "").strip().lower()
            every = "" if every in ("none", "once", "no", "never", "null") else every
            try:
                when = datetime.fromisoformat(raw).replace(tzinfo=None)
            except ValueError:
                when = None
            if when and not every:
                return self.add_reminder(when, text)
            if when:
                got = self._plan(f"remind me {every} at {when:%H:%M} {'am' if when.hour < 12 else 'pm'}", when.date())
            else:
                got = self._plan(f"remind me {every} {raw}")
            if every and isinstance(got, dict) and not got["every"]:
                got = CANT_REPEAT
            if got is None:
                return f"I couldn't tell when {raw!r} is. Use YYYY-MM-DDTHH:MM or words like 'friday at 3'."
            return got if isinstance(got, str) else self._set(got, text)
        if name == "list_reminders":
            return self.list_reminders() + ("" if not self._get("timers") else " " + self.time_left())
        if name == "add_todo":
            return self.add_todo(args.get("item", ""))
        if name == "list_todos":
            return "; ".join(self._get("todos")) or "The to-do list is empty."
        if name == "complete_todo":
            return self.complete_todo(str(args.get("item", "")))
        return None
