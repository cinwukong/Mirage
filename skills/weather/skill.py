"""
Weather: now, any day up to two weeks ahead, weekends and weeks, and single hours or parts of a day, for your city or a
city you name ("weather in Paris on Saturday at 5"), from Open-Meteo (free, no key). Your city's place is looked up once
and remembered until you change the city.

What you say is taken apart in two steps: the words about time are found and taken out (take_time), and what's left is
searched for a place. Days and hours are the place's own: the service says what time it is there.
"""

import json
import re
import urllib.request
from collections import Counter
from datetime import date, datetime, timedelta
from urllib.parse import quote

DAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
WET = r"(?:rain|snow|hail|storm)(?:ing)?|(?:be )?(?:sunny|cloudy|windy|foggy|dry|wet|warm|cold|hot|freezing|icy|snowy|rainy)"
ASKS = re.compile(r"^(?:what'?s|what is|how'?s|how is|tell me|will) (?:the )?(?:weather|temperature)\b|^weather\b|"
                  r"\bweather (?:today|tomorrow|like|forecast)\b|"
                  r"\bhow (?:hot|cold|warm) (?:is it|will it (?:be|get)|is it (?:going to|gonna) (?:be|get))\b|"
                  rf"\b(?:will it|is it (?:going to |gonna )?)(?: ?(?:{WET}))\b|\bdo i need (?:an umbrella|a jacket|a coat)\b|"
                  r"^what(?:'?s| is) the forecast(?: (?:for|on|this|next|today|tomorrow|in) (?!my |the |our |your ).*)?$")
NUMBERS = {"a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9,
           "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14, "couple of": 2, "a couple of": 2, "few": 3, "a few": 3}
N = r"(\d{1,3}|" + "|".join(sorted(NUMBERS, key=len, reverse=True)) + ")"
PART = r"(morning|afternoon|evening|night)"
PARTS = {"morning": (6, 12), "afternoon": (12, 18), "evening": (18, 24), "night": (18, 24)}  # from, to (not included)
# places that are said with "the"; any other "the" isn't a place ("in the morning")
THE = r"(?:the (?=uk\b|us\b|usa\b|united|netherlands\b|philippines\b|bahamas\b|maldives\b|czech))?"
PLACE = re.compile(rf"\b(?:in|for|at) {THE}(?!the |a |an |my |your |our |it\b|home\b|general\b|celsius\b|fahrenheit\b|degrees\b|"
                   r"detail\b|here\b)([^\W\d_][\w .'’-]*)$")
# commands that only mention the weather
OTHERS = re.compile(r"(?:please )?(?:open|close|remind|add|put|search|google|look up|play|message|dm|send|tell \w+ on|type|write|"
                    r"remember|forget|note|set) ")
CODES = {
    0: "clear skies", 1: "mostly clear", 2: "partly cloudy", 3: "overcast", 45: "fog", 48: "icy fog",
    51: "light drizzle", 53: "drizzle", 55: "heavy drizzle", 56: "freezing drizzle", 57: "freezing drizzle",
    61: "light rain", 63: "rain", 65: "heavy rain", 66: "freezing rain", 67: "freezing rain",
    71: "light snow", 73: "snow", 75: "heavy snow", 77: "snow grains", 80: "light showers",
    81: "showers", 82: "heavy showers", 85: "snow showers", 86: "heavy snow showers",
    95: "thunderstorms", 96: "thunderstorms with hail", 99: "thunderstorms with hail",
}
ALIASES = {"uk": "united kingdom", "england": "london", "us": "united states", "usa": "united states", "nyc": "new york",
           "la": "los angeles"}  # (there's a place called Uk in Siberia)
NO_CITY = "Tell me your city first: it's on the Skills page, under Weather. Or ask for the weather in a city."
TOO_FAR = "I can only see about two weeks ahead."
OVER = "That part of the day is over."
AHEAD = 16  # how many days the service knows, today included


def get_json(url):
    req = urllib.request.Request(url, headers={"User-Agent": "Mirage"})
    with urllib.request.urlopen(req, timeout=10) as r:
        return json.loads(r.read().decode("utf-8"))


class NotFound(Exception):
    pass


class When:
    """What you asked about. day: a number of days from now, a weekday's name, "weekend", "week" or a date. next: "next
    Friday". hour: 0-23. part: a part of the day. in_hours: hours from now. far: further than anyone can see."""
    def __init__(self):
        self.day, self.next, self.hour, self.ampm = 0, False, None, False
        self.part, self.in_hours, self.far = "", None, False
        self.said_day = False  # a day was named, rather than today understood

    def plain(self):
        """Just now and today, or just tomorrow: the short answers."""
        return self.day in (0, 1) and self.hour is None and not self.part and self.in_hours is None


def number(word) -> int:
    return int(word) if word.isdigit() else NUMBERS[word]


def take_time(text) -> tuple:
    """(When, the text without the words about time)."""
    w, t = When(), " " + " ".join(text.split()) + " "

    def take(pattern):
        nonlocal t
        m = re.search(r"(?<= )" + pattern + r"(?= )", t)
        if m:
            t = " " + " ".join((t[:m.start()] + " " + t[m.end():]).split()) + " "
        return m

    def day(value):
        w.day, w.said_day = value, True
    m = take(rf"in {N} hours?")
    if m:
        w.in_hours = number(m.group(1))
    else:
        take(r"in (?:half an hour|a bit|a while|a minute|a moment|(?:\w+ ){1,2}minutes?)")  # as good as now
    m = take(rf"in {N} (day|week|month)s?")
    if m:
        day(number(m.group(1)) * {"day": 1, "week": 7, "month": 31}[m.group(2)])
    elif take(r"(?:on |for )?(?:the )?day after tomorrow"):
        day(2)
    elif take(r"next (?:month|year)"):
        w.far = True
    else:
        m = take(rf"(?:on |for )?tomorrow(?: {PART})?")
        if m:
            day(1)
            w.part = m.group(1) or ""
        elif take(r"tonight"):
            w.part = "night"
    m = take(r"(?:on |for |over |at )?(?:the |this |(next ))?weekend")
    if m:
        day("weekend")
        w.next = bool(m.group(1))
    m = take(r"(?:on |for )?(this|next) week")
    if m:
        day("week")
        w.next = m.group(1) == "next"
    m = take(r"(?:on |for )?(?:this |(next ))?(" + "|".join(DAYS) + rf")s?(?: {PART})?")
    if m:
        day(m.group(2))
        w.next, w.part = bool(m.group(1)), m.group(3) or w.part
    m = take(r"(?:on |for )?(\d{4}-\d\d-\d\d)")
    if m:
        day(m.group(1))
    m = take(rf"(?:this|in the|on the|during the) {PART}") or take(r"(?:at|by) (night)")
    if m:
        w.part = m.group(1)
    if take(r"(?:at|around|by) (?:noon|midday|lunch|lunchtime)"):
        w.hour, w.ampm = 12, True
    elif take(r"(?:at|around|by) midnight"):
        w.hour, w.ampm = 0, True
    else:
        hour = r"(\d{1,2}|" + "|".join(k for k in NUMBERS if " " not in k and k not in ("a", "an", "few")) + ")"
        m = take(rf"(?:at|around|by) (half past |quarter past )?{hour}(?:[:. ][0-5]\d)?(?: o'?clock)?(?: ?(am|pm|a\.m\.|p\.m\.))?")
        if m and number(m.group(2)) <= 23:
            w.hour, half = number(m.group(2)), (m.group(3) or "")[:1]
            if half == "p" and w.hour < 12:
                w.hour += 12
            if half == "a" and w.hour == 12:
                w.hour = 0
            w.ampm = bool(half) or w.hour > 12
    take(r"(?:later )?today|right now|now|currently|at the moment|outside")
    return w, t.strip()


class Skill:
    def __init__(self, mirage, fetch=None):
        self.m = mirage
        self.fetch = fetch or get_json

    # ---- commands ----
    def claim(self, text):
        text = text.strip().rstrip("?")
        if not ASKS.search(text) or OTHERS.match(text):
            return None
        when, rest = take_time(text)
        m = PLACE.search(rest)
        city = m.group(1).strip() if m else ""
        return 2, lambda: self.report(when, city)

    def settings_changed(self, key):
        if key == "city":
            self.m.settings.set("place", None)  # look the new city up next time

    # ---- where ----
    def _place(self, city):
        """{lat, lon, name} for a city, or None."""
        city = ALIASES.get(city.lower(), city)
        data = self.fetch("https://geocoding-api.open-meteo.com/v1/search?name=" + quote(city)
                          + "&count=1&language=en&format=json")
        hit = (data.get("results") or [None])[0]
        if not hit:
            return None
        return {"lat": hit["latitude"], "lon": hit["longitude"], "name": hit.get("name", city)}

    def _home(self):
        place = self.m.settings.get("place")
        if place:
            return place
        city = (self.m.settings.get("city") or "").strip()
        if not city:
            return None
        place = self._place(city)
        if not place:
            raise NotFound(city)
        self.m.settings.set("place", place)  # so it's looked up once
        return place

    # ---- the weather ----
    def report(self, when=None, city=""):
        when = when or When()
        if when.far or isinstance(when.day, int) and when.day >= AHEAD:
            return TOO_FAR
        try:
            if city:
                place = self._place(city)
                if not place:
                    raise NotFound(city)
            else:
                place = self._home()
                if not place:
                    return NO_CITY
            return self._answer(place, when)
        except NotFound as e:
            return f"I couldn't find {e}."
        except Exception as e:
            self.m.log(f"Weather failed: {type(e).__name__}: {e}")
            return "I couldn't get the weather right now."

    def _forecast(self, place, days, hourly):
        unit = "&temperature_unit=fahrenheit" if self.m.settings.get("units") == "fahrenheit" else ""
        return self.fetch(f"https://api.open-meteo.com/v1/forecast?latitude={place['lat']}&longitude={place['lon']}"
                          "&current=temperature_2m,apparent_temperature,weather_code,wind_speed_10m"
                          "&daily=weather_code,temperature_2m_min,temperature_2m_max,precipitation_probability_max"
                          + ("&hourly=temperature_2m,weather_code,precipitation_probability" if hourly else "")
                          + f"&timezone=auto&forecast_days={days}" + unit)

    def _answer(self, place, when):
        hourly = when.hour is not None or bool(when.part) or when.in_hours is not None
        near = when.day in (0, 1) and (when.in_hours or 0) <= 12
        d = self._forecast(place, (3 if hourly else 2) if near else AHEAD, hourly)
        name, now = place["name"], datetime.fromisoformat(d["current"]["time"])
        if when.in_hours is not None:
            return self._hour(d, name, now, now + timedelta(hours=when.in_hours))
        if when.day in ("weekend", "week"):
            return self._span(d, name, now.date(), when)
        n = self._days_from(now.date(), when)
        if n is None or n >= len(d["daily"]["time"]) or d["daily"]["temperature_2m_max"][n] is None:
            return TOO_FAR
        if when.part:
            return self._part(d, name, now, n, when)
        if when.hour is not None:
            return self._hour(d, name, now, self._pick_hour(now, n, when))
        if n == 0:
            return self._now(d, name)
        return f"{self._called(now.date(), n)} in {name}: {self._day(d, n)}."

    @staticmethod
    def _days_from(today, when):
        """How many days from today, at the place; None for a day in the past or that isn't one."""
        if isinstance(when.day, int):
            return when.day
        if when.day in DAYS:
            n = (DAYS.index(when.day) - today.weekday()) % 7
            return n or (7 if when.next else 0)
        try:
            n = (date.fromisoformat(when.day) - today).days
        except ValueError:
            return None
        return n if n >= 0 else None

    @staticmethod
    def _called(today, n):
        """A day the way it's said: "Today", "Tomorrow", "On Saturday", "On Thursday 10 December"."""
        day = today + timedelta(days=n)
        return "Today" if n == 0 else "Tomorrow" if n == 1 else f"On {day:%A}" if n < 7 else f"On {day:%A} {day.day} {day:%B}"

    @staticmethod
    def _degrees(low, high):
        low, high = round(low), round(high)
        return f"{low} to {high} degrees" if low != high else f"{low} degrees"

    @staticmethod
    def _chance(p):
        return "" if p is None else f", {p} percent chance of rain"

    def _day(self, d, n):
        x = d["daily"]
        return (f"{CODES.get(x['weather_code'][n], 'mixed weather')}, "
                + self._degrees(x["temperature_2m_min"][n], x["temperature_2m_max"][n])
                + self._chance(x["precipitation_probability_max"][n]))

    def _now(self, d, name):
        now, x = d["current"], d["daily"]
        return (f"It's {round(now['temperature_2m'])} degrees and {CODES.get(now['weather_code'], 'mixed weather')} "
                f"in {name}, feels like {round(now['apparent_temperature'])}. "
                f"Today: {round(x['temperature_2m_min'][0])} to {round(x['temperature_2m_max'][0])}"
                f"{self._chance(x['precipitation_probability_max'][0])}.")

    @staticmethod
    def _pick_hour(now, n, when):
        """The moment "at 5" means. Without am or pm: the next 5 o'clock today, or the afternoon on another day."""
        at = datetime(now.year, now.month, now.day) + timedelta(days=n, hours=when.hour)
        if n == 0:
            if not when.ampm and when.hour < 12 and at.hour < now.hour:
                at += timedelta(hours=12)
            if at + timedelta(hours=1) <= now and not when.said_day:
                at += timedelta(days=1)
        elif not when.ampm and 1 <= when.hour <= 7:
            at += timedelta(hours=12)
        return at

    def _hour(self, d, name, now, at):
        key, x = at.strftime("%Y-%m-%dT%H:00"), d["hourly"]
        if key not in x["time"] or x["temperature_2m"][x["time"].index(key)] is None:
            return TOO_FAR
        i, n = x["time"].index(key), (at.date() - now.date()).days
        day = "At" if n == 0 else self._called(now.date(), n) + " at"
        return (f"{day} {at:%H}:00 in {name}: {CODES.get(x['weather_code'][i], 'mixed weather')}, "
                f"{round(x['temperature_2m'][i])} degrees{self._chance(x['precipitation_probability'][i])}.")

    def _part(self, d, name, now, n, when):
        first, end = PARTS[when.part]
        day, x = (now.date() + timedelta(days=n)).isoformat(), d["hourly"]
        hours = [h for h in range(first, end) if n or h >= now.hour]
        rows = [x["time"].index(f"{day}T{h:02d}:00") for h in hours if f"{day}T{h:02d}:00" in x["time"]]
        rows = [i for i in rows if x["temperature_2m"][i] is not None]
        if not rows:
            return OVER
        temps = [x["temperature_2m"][i] for i in rows]
        chances = [(x["precipitation_probability"][i], i) for i in rows if x["precipitation_probability"][i] is not None]
        called = {0: "Tonight" if when.part == "night" else f"This {when.part}"}.get(n, f"{self._called(now.date(), n)} {when.part}")
        out = f"{called} in {name}: {self._degrees(min(temps), max(temps))}"
        most = max(chances, key=lambda c: c[0]) if chances else (0, 0)
        if most[0] >= 30:
            return out + f", up to {most[0]} percent chance of rain, most around {x['time'][most[1]][11:16]}."
        usual = Counter(x["weather_code"][i] for i in rows).most_common(1)[0][0]
        return out + f", {CODES.get(usual, 'mixed weather')}" + self._chance(most[0] if chances else None) + "."

    def _span(self, d, name, today, when):
        """A weekend, day by day; or a week in one sentence."""
        x, last = d["daily"], len([v for v in d["daily"]["temperature_2m_max"] if v is not None])  # the days it knows
        monday = -today.weekday() + (7 if when.next else 0)  # of that week, in days from today
        if when.day == "weekend":
            days = [n for n in (monday + 5, monday + 6) if 0 <= n < last]
            if not days:
                return TOO_FAR
            one = lambda n: (self._called(today, n)[3:] if n > 1 else f"{today + timedelta(days=n):%A}") + " " + self._day(d, n)
            return f"{'Next' if when.next else 'This'} weekend in {name}: " + "; ".join(one(n) for n in days) + "."
        days = [n for n in range(monday, monday + 7) if 0 <= n < last]
        if not days:
            return TOO_FAR
        low, high = min(x["temperature_2m_min"][n] for n in days), max(x["temperature_2m_max"][n] for n in days)
        called = "Next week" if when.next else "The rest of this week" if today.weekday() else "This week"
        out = f"{called} in {name}: {self._degrees(low, high)}."
        wet = [(x["precipitation_probability_max"][n], -n) for n in days if x["precipitation_probability_max"][n] is not None]
        if not wet:
            return out
        most = max(wet)
        if most[0] < 30:
            return out + " Rain isn't likely."
        return out + f" Rain is most likely on {today + timedelta(days=-most[1]):%A}, {most[0]} percent."

    # ---- for the brain ----
    def tools(self):
        return [("get_weather", "The weather now, on a day up to two weeks ahead, or at an hour. day: 'today', 'tomorrow', a "
                 "weekday, 'this weekend', 'next week', YYYY-MM-DD, 'tomorrow at 17' or 'tonight'. "
                 "city: a city's name, or '' for the user's own city.", {"day": str, "city": str})]

    def run_tool(self, name, args):
        when, _ = take_time(str(args.get("day") or "").lower()[:60])
        return self.report(when, str(args.get("city") or "").strip()[:80])
