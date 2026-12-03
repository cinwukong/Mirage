"""The Weather skill (skills/weather/skill.py): today and tomorrow, at home or in a city you name, from Open-Meteo."""
import importlib.util
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import parse_qs, urlparse

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("weather_skill", ROOT / "skills" / "weather" / "skill.py")
weather_skill = importlib.util.module_from_spec(spec)
spec.loader.exec_module(weather_skill)

PLACES = {"stockholm": {"name": "Stockholm", "country": "Sweden", "latitude": 59.33, "longitude": 18.07},
          "los angeles": {"name": "Los Angeles", "country": "United States", "latitude": 34.05, "longitude": -118.24},
          "malmö": {"name": "Malmö", "country": "Sweden", "latitude": 55.6, "longitude": 13.0},
          "uk": {"name": "Uk", "country": "Russia", "latitude": 60.0, "longitude": 100.0},
          "united kingdom": {"name": "United Kingdom", "country": "", "latitude": 54.8, "longitude": -2.7},
          "new york": {"name": "New York", "country": "United States", "latitude": 40.7, "longitude": -74.0},
          "paris": {"name": "Paris", "country": "France", "latitude": 48.85, "longitude": 2.35}}
NOW = datetime(2026, 12, 3, 10, 15)  # a Thursday, where the weather is asked about


def forecast(days, hourly, now=NOW, no_chance=False):
    """What the service answers: 16 days of made-up weather, each day and hour different enough to tell apart."""
    dates = [now.date() + timedelta(days=n) for n in range(days)]
    chance = [80, 5, 20, 30, 10, 60, 15] + [25] * 9
    d = {"current": {"time": now.strftime("%Y-%m-%dT%H:%M"), "temperature_2m": 4.4, "apparent_temperature": 1.2, "weather_code": 61,
                     "wind_speed_10m": 12},
         "daily": {"time": [x.isoformat() for x in dates], "weather_code": ([61, 0, 3, 71] + [2] * 12)[:days],
                   "temperature_2m_min": ([1.6, -2.4] + [float(n) for n in range(2, 16)])[:days],
                   "temperature_2m_max": ([5.5, 3.1] + [float(n + 10) for n in range(2, 16)])[:days],
                   "precipitation_probability_max": [None] * days if no_chance else chance[:days]}}
    if hourly:
        hours = [(x, h) for x in dates for h in range(24)]
        d["hourly"] = {"time": [f"{x.isoformat()}T{h:02d}:00" for x, h in hours],
                       "temperature_2m": [h / 2 for x, h in hours],
                       "weather_code": [63 if h == 21 else 3 for x, h in hours],
                       "precipitation_probability": [90 if h == 21 else h for x, h in hours]}
    return d


class Settings(dict):
    def set(self, key, value):
        self[key] = value


class FakeMirage:
    def __init__(self):
        self.settings = Settings(city="Stockholm")
        self.logged = []

    def log(self, msg):
        self.logged.append(msg)


class WeatherTest(unittest.TestCase):
    def setUp(self):
        self.m = FakeMirage()
        self.asked, self.now, self.no_chance, self.known = [], NOW, False, 16
        self.skill = weather_skill.Skill(self.m, fetch=self.fetch)

    def fetch(self, url):
        self.asked.append(url)
        u = urlparse(url)
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        if "geocoding" in u.netloc:
            hit = PLACES.get(q["name"].lower())
            return {"results": [hit]} if hit else {}
        if q.get("latitude") == "0":
            raise OSError("offline")
        d = forecast(int(q["forecast_days"]), "hourly" in q, self.now, self.no_chance)
        for key in ("weather_code", "temperature_2m_min", "temperature_2m_max", "precipitation_probability_max"):
            d["daily"][key] = [v if n < self.known else None for n, v in enumerate(d["daily"][key])]
        if "hourly" in q:
            for key in ("temperature_2m", "weather_code", "precipitation_probability"):
                d["hourly"][key] = [v if n // 24 < self.known else None for n, v in enumerate(d["hourly"][key])]
        return d

    def say(self, text):
        c = self.skill.claim(text)
        self.assertIsNotNone(c, text)
        return c[1]()

    def test_today_at_home(self):
        self.assertEqual(self.say("what's the weather"),
                         "It's 4 degrees and light rain in Stockholm, feels like 1. Today: 2 to 6, 80 percent chance of rain.")

    def test_tomorrow(self):
        self.assertEqual(self.say("will it rain tomorrow"),
                         "Tomorrow in Stockholm: clear skies, -2 to 3 degrees, 5 percent chance of rain.")

    def test_many_ways_to_ask(self):
        for said in ("weather", "how's the weather today", "what is the temperature", "how cold is it",
                     "is it going to snow", "do i need an umbrella", "what's the weather like", "weather forecast"):
            self.assertIsNotNone(self.skill.claim(said), said)
        for said in ("is it raining", "will it be sunny tomorrow", "how warm will it get on saturday", "what's the forecast for friday",
                     "will it snow this weekend", "how hot will it be at noon", "do i need a jacket tonight"):
            self.assertIsNotNone(self.skill.claim(said), said)
        for said in ("tell me a joke", "open the weather app", "i like the weather", "what's the forecast for my company",
                     "will it work on friday", "how hot is the sun", "remind me to check the weather tomorrow at 9",
                     "add check the weather tomorrow to my to-do list", "search for weather today", "play weather today",
                     "message bob on discord saying will it rain tomorrow", "remember that i like the weather today"):
            self.assertIsNone(self.skill.claim(said), said)

    def test_a_city_you_name(self):
        self.assertTrue(self.say("what's the weather in paris").endswith("in Paris, feels like 1. Today: 2 to 6, 80 percent chance of rain."))
        self.assertTrue(self.say("will it rain in paris tomorrow").startswith("Tomorrow in Paris:"))
        self.assertEqual(self.say("what's the weather in atlantis"), "I couldn't find atlantis.")
        self.assertTrue(self.say("is it going to rain in the afternoon").startswith("This afternoon in Stockholm"))
        for said in ("what's the weather for today", "will it rain in five minutes", "weather in a bit",
                     "how's the weather in my city"):
            self.assertTrue(self.say(said).startswith("It's 4 degrees"), said)  # not a city
        self.assertTrue(self.say("how's the weather for tomorrow").startswith("Tomorrow in Stockholm"))
        self.assertIn("in Los Angeles", self.say("how's the weather in los angeles tonight"))
        self.assertTrue(self.say("will it rain in paris tomorrow morning").startswith("Tomorrow morning in Paris"))
        self.assertTrue(self.say("what's the weather for tonight").startswith("Tonight in Stockholm"))

    def test_your_city_is_looked_up_once(self):
        self.say("what's the weather")
        self.say("what's the weather")
        self.assertEqual(sum("geocoding" in u for u in self.asked), 1)
        self.m.settings["city"] = "Paris"
        self.skill.settings_changed("city")
        self.assertIn("Paris", self.say("what's the weather"))

    def test_no_city_yet(self):
        self.m.settings["city"] = ""
        self.assertEqual(self.say("what's the weather"),
                         "Tell me your city first: it's on the Skills page, under Weather. Or ask for the weather in a city.")

    # ---- other days ----
    def test_a_weekday(self):
        self.assertEqual(self.say("what's the weather on saturday"),
                         "On Saturday in Stockholm: overcast, 2 to 12 degrees, 20 percent chance of rain.")
        self.assertEqual(self.say("will it rain on friday"), self.say("will it rain tomorrow"))
        self.assertTrue(self.say("weather on thursday").startswith("It's 4 degrees"))  # that's today
        self.assertTrue(self.say("weather next thursday").startswith("On Thursday 10 December in Stockholm: partly cloudy, 7 to 17"))
        self.assertTrue(self.say("what's the forecast for sunday").startswith("On Sunday in Stockholm: light snow, 3 to 13"))

    def test_days_from_now(self):
        self.assertTrue(self.say("what's the weather in 3 days").startswith("On Sunday in Stockholm"))
        self.assertTrue(self.say("will it rain in two days").startswith("On Saturday in Stockholm"))
        self.assertTrue(self.say("will it rain the day after tomorrow").startswith("On Saturday in Stockholm"))
        self.assertTrue(self.say("weather in a week").startswith("On Thursday 10 December in Stockholm"))
        for said in ("weather in 20 days", "weather next month", "weather in two months", "will it rain in 3 weeks"):
            self.assertEqual(self.say(said), "I can only see about two weeks ahead.", said)

    def test_weekends_and_weeks(self):
        self.assertEqual(self.say("what's the weather this weekend"),
                         "This weekend in Stockholm: Saturday overcast, 2 to 12 degrees, 20 percent chance of rain; "
                         "Sunday light snow, 3 to 13 degrees, 30 percent chance of rain.")
        self.assertTrue(self.say("weather next weekend in paris").startswith("Next weekend in Paris: Saturday 12 December partly cloudy, 9 to 19"))
        self.assertEqual(self.say("what's the weather next week"),
                         "Next week in Stockholm: 4 to 20 degrees. Rain is most likely on Tuesday, 60 percent.")
        self.assertEqual(self.say("weather this week"),
                         "The rest of this week in Stockholm: -2 to 13 degrees. Rain is most likely on Thursday, 80 percent.")
        self.now = datetime(2026, 12, 6, 9, 0)  # a Sunday: its weekend is nearly over
        self.assertTrue(self.say("weather this weekend").startswith("This weekend in Stockholm: Sunday light rain"))

    # ---- hours ----
    def test_an_hour(self):
        self.assertEqual(self.say("will it rain at 5"), "At 17:00 in Stockholm: overcast, 8 degrees, 17 percent chance of rain.")
        self.assertTrue(self.say("will it rain at 9").startswith("At 21:00 in Stockholm: rain, 10 degrees, 90 percent"))
        self.assertTrue(self.say("what's the weather at half past five").startswith("At 17:00"))
        self.assertTrue(self.say("how cold is it at 11 am").startswith("At 11:00 in Stockholm"))
        self.assertTrue(self.say("will it rain at 8 am").startswith("Tomorrow at 08:00 in Stockholm"))  # past today
        self.assertTrue(self.say("will it rain at noon").startswith("At 12:00"))
        self.assertTrue(self.say("will it rain at 18:30").startswith("At 18:00"))
        self.assertTrue(self.say("will it rain in an hour").startswith("At 11:00"))
        self.assertTrue(self.say("is it going to rain in 2 hours").startswith("At 12:00"))
        self.assertTrue(self.say("will it rain in 20 hours").startswith("Tomorrow at 06:00"))

    def test_an_hour_on_another_day(self):
        self.assertTrue(self.say("will it rain tomorrow at 9").startswith("Tomorrow at 09:00 in Stockholm"))
        self.assertTrue(self.say("will it rain at 5 tomorrow").startswith("Tomorrow at 17:00 in Stockholm"))
        self.assertTrue(self.say("what's the weather in paris on saturday at 5 pm").startswith("On Saturday at 17:00 in Paris"))
        self.assertTrue(self.say("will it rain on saturday at 5 in new york").startswith("On Saturday at 17:00 in New York"))

    def test_part_of_a_day(self):
        self.assertEqual(self.say("will it rain tonight"),
                         "Tonight in Stockholm: 9 to 12 degrees, up to 90 percent chance of rain, most around 21:00.")
        self.assertTrue(self.say("what's the weather this evening").startswith("This evening in Stockholm"))
        self.assertTrue(self.say("will it rain tomorrow morning").startswith("Tomorrow morning in Stockholm: 3 to 6 degrees"))
        self.assertTrue(self.say("weather on saturday afternoon").startswith("On Saturday afternoon in Stockholm: 6 to 8 degrees"))
        self.assertTrue(self.say("will it rain in the afternoon").startswith("This afternoon in Stockholm"))
        self.assertTrue(self.say("weather this morning").startswith("This morning in Stockholm: 5 to 6 degrees"))  # what's left of it
        self.now = datetime(2026, 12, 3, 15, 0)
        self.assertEqual(self.say("weather this morning"), "That part of the day is over.")

    def test_the_service_may_not_know_the_chance_of_rain(self):
        self.no_chance = True
        self.assertEqual(self.say("what's the weather on saturday"), "On Saturday in Stockholm: overcast, 2 to 12 degrees.")
        self.assertEqual(self.say("weather next week"), "Next week in Stockholm: 4 to 20 degrees.")

    def test_days_the_service_has_no_numbers_for_yet(self):
        self.known = 8
        for said in ("weather in 10 days", "weather in 10 days at noon", "weather next weekend"):
            self.assertEqual(self.say(said), "I can only see about two weeks ahead.", said)
        self.assertTrue(self.say("weather next week").startswith("Next week in Stockholm: 4 to 17 degrees"))  # the part it knows
        self.assertTrue(self.say("weather on saturday").startswith("On Saturday"))

    def test_one_temperature_is_said_once(self):
        self.now = datetime(2026, 12, 3, 23, 5)
        self.assertTrue(self.say("what's the weather tonight").startswith("Tonight in Stockholm: 12 degrees, "))

    def test_only_what_is_needed_is_asked_for(self):
        self.say("what's the weather")
        self.assertIn("forecast_days=2", self.asked[-1])
        self.assertNotIn("hourly", self.asked[-1])
        self.say("weather on saturday")
        self.assertIn("forecast_days=16", self.asked[-1])
        self.assertNotIn("hourly", self.asked[-1])
        self.say("will it rain at 5")
        self.assertIn("hourly", self.asked[-1])

    def test_cities_with_other_letters_and_some_countries(self):
        self.assertIn("in Malmö", self.say("what's the weather in malmö"))
        self.assertIn("in Malmö", self.say("will it rain in malmö tomorrow"))
        self.assertIn("in United Kingdom", self.say("weather in the uk"))
        self.assertIn("in Stockholm", self.say("what's the weather in celsius"))
        self.assertIn("in Stockholm", self.say("weather at home"))

    def test_fahrenheit(self):
        self.m.settings["units"] = "fahrenheit"
        self.say("what's the weather")
        self.assertIn("temperature_unit=fahrenheit", self.asked[-1])

    def test_offline(self):
        self.skill._place = lambda city: {"lat": 0, "lon": 0, "name": "Nowhere"}
        self.assertEqual(self.say("what's the weather"), "I couldn't get the weather right now.")
        self.assertTrue(self.m.logged)

    def test_the_brain_can_ask_too(self):
        self.assertEqual([t[0] for t in self.skill.tools()], ["get_weather"])
        self.assertTrue(self.skill.run_tool("get_weather", {"day": "tomorrow", "city": ""}).startswith("Tomorrow in Stockholm"))
        self.assertIn("Paris", self.skill.run_tool("get_weather", {"day": "today", "city": "Paris"}))
        for day, start in (("Saturday", "On Saturday in"), ("2026-12-06", "On Sunday in"), ("this weekend", "This weekend"),
                           ("tomorrow at 17", "Tomorrow at 17:00"), ("in 3 days", "On Sunday"), ("", "It's 4 degrees"),
                           ("gibberish", "It's 4 degrees"), ("2027-05-01", "I can only see")):
            self.assertTrue(self.skill.run_tool("get_weather", {"day": day, "city": ""}).startswith(start), day)


if __name__ == "__main__":
    unittest.main()
