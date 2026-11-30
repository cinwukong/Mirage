"""
Weather: today's and tomorrow's weather for your city, or a city you name ("weather in Paris"), from Open-Meteo
(free, no key). Your city's place is looked up once and remembered until you change the city.
"""

import json
import re
import urllib.request
from urllib.parse import quote

ASKS = re.compile(r"^(?:what'?s|what is|how'?s|how is|tell me) (?:the )?(?:weather|temperature)\b|^weather\b|"
                  r"\bweather (?:today|tomorrow|like|forecast)\b|\bhow (?:hot|cold|warm) is it\b|"
                  r"\b(?:will|is) it (?:going to )?(?:rain|snow)\b|\bdo i need (?:an umbrella|a jacket)\b")
FURTHER = re.compile(r"\bnext (?:week|month)\b|\bthis (?:week|weekend)\b|\bin \d+ days\b|\bday after tomorrow\b|"
                     r"\bon (?:mon|tues|wednes|thurs|fri|satur|sun)day\b")  # beyond tomorrow: the brain's
WHEN = r"(?:(?:today|tomorrow|this) (?:morning|afternoon|evening|night)|today|tomorrow|tonight|right now|now)"
CITY = re.compile(rf"\b(?:in|for) (?!the |a |an |my |{WHEN}\??$)(?!.*\b(?:minutes?|hours?|seconds?|bit|while)\b)"
                  rf"([a-z][a-z .'-]*?)(?: {WHEN})?\??$")
CODES = {
    0: "clear skies", 1: "mostly clear", 2: "partly cloudy", 3: "overcast", 45: "fog", 48: "icy fog",
    51: "light drizzle", 53: "drizzle", 55: "heavy drizzle", 56: "freezing drizzle", 57: "freezing drizzle",
    61: "light rain", 63: "rain", 65: "heavy rain", 66: "freezing rain", 67: "freezing rain",
    71: "light snow", 73: "snow", 75: "heavy snow", 77: "snow grains", 80: "light showers",
    81: "showers", 82: "heavy showers", 85: "snow showers", 86: "heavy snow showers",
    95: "thunderstorms", 96: "thunderstorms with hail", 99: "thunderstorms with hail",
}
NO_CITY = "Tell me your city first: it's on the Skills page, under Weather. Or ask for the weather in a city."


def get_json(url):
    req = urllib.request.Request(url, headers={"User-Agent": "Mirage"})
    with urllib.request.urlopen(req, timeout=10) as r:
        return json.loads(r.read().decode("utf-8"))


class NotFound(Exception):
    pass


class Skill:
    def __init__(self, mirage, fetch=None):
        self.m = mirage
        self.fetch = fetch or get_json

    # ---- commands ----
    def claim(self, text):
        if not ASKS.search(text) or FURTHER.search(text) or text.startswith(("open ", "close ")):
            return None
        m = CITY.search(text)
        city = m.group(1).strip() if m else ""
        day = "tomorrow" if "tomorrow" in text else "today"
        return 2, lambda: self.report(day, city)

    def settings_changed(self, key):
        if key == "city":
            self.m.settings.set("place", None)  # look the new city up next time

    # ---- the weather ----
    def _place(self, city):
        """{lat, lon, name} for a city, or None."""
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

    def report(self, day="today", city=""):
        try:
            if city:
                place = self._place(city)
                if not place:
                    raise NotFound(city)
            else:
                place = self._home()
                if not place:
                    return NO_CITY
            return self._forecast(place, day)
        except NotFound as e:
            return f"I couldn't find {e}."
        except Exception as e:
            self.m.log(f"Weather failed: {type(e).__name__}: {e}")
            return "I couldn't get the weather right now."

    def _forecast(self, place, day):
        unit = "&temperature_unit=fahrenheit" if self.m.settings.get("units") == "fahrenheit" else ""
        d = self.fetch(f"https://api.open-meteo.com/v1/forecast?latitude={place['lat']}&longitude={place['lon']}"
                       "&current=temperature_2m,apparent_temperature,weather_code,wind_speed_10m"
                       "&daily=weather_code,temperature_2m_min,temperature_2m_max,precipitation_probability_max"
                       "&timezone=auto&forecast_days=2" + unit)
        daily, name = d["daily"], place["name"]
        if day == "tomorrow":
            return (f"Tomorrow in {name}: {CODES.get(daily['weather_code'][1], 'mixed weather')}, "
                    f"{round(daily['temperature_2m_min'][1])} to {round(daily['temperature_2m_max'][1])} degrees, "
                    f"{daily['precipitation_probability_max'][1]} percent chance of rain.")
        now = d["current"]
        return (f"It's {round(now['temperature_2m'])} degrees and {CODES.get(now['weather_code'], 'mixed weather')} "
                f"in {name}, feels like {round(now['apparent_temperature'])}. "
                f"Today: {round(daily['temperature_2m_min'][0])} to {round(daily['temperature_2m_max'][0])}, "
                f"{daily['precipitation_probability_max'][0]} percent chance of rain.")

    # ---- for the brain ----
    def tools(self):
        return [("get_weather", "The weather today or tomorrow. day: 'today' or 'tomorrow'. "
                 "city: a city's name, or '' for the user's own city.", {"day": str, "city": str})]

    def run_tool(self, name, args):
        day = "tomorrow" if str(args.get("day", "")).strip().lower() == "tomorrow" else "today"
        return self.report(day, str(args.get("city") or "").strip()[:80])
