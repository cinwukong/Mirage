"""The Weather skill (skills/weather/skill.py): today and tomorrow, at home or in a city you name, from Open-Meteo."""
import importlib.util
import unittest
from pathlib import Path
from urllib.parse import parse_qs, urlparse

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("weather_skill", ROOT / "skills" / "weather" / "skill.py")
weather_skill = importlib.util.module_from_spec(spec)
spec.loader.exec_module(weather_skill)

PLACES = {"stockholm": {"name": "Stockholm", "country": "Sweden", "latitude": 59.33, "longitude": 18.07},
          "los angeles": {"name": "Los Angeles", "country": "United States", "latitude": 34.05, "longitude": -118.24},
          "paris": {"name": "Paris", "country": "France", "latitude": 48.85, "longitude": 2.35}}
FORECAST = {"current": {"temperature_2m": 4.4, "apparent_temperature": 1.2, "weather_code": 61, "wind_speed_10m": 12},
            "daily": {"weather_code": [61, 0], "temperature_2m_min": [1.6, -2.4], "temperature_2m_max": [5.5, 3.1],
                      "precipitation_probability_max": [80, 5]}}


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
        self.asked = []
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
        return FORECAST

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
        for said in ("tell me a joke", "open the weather app", "weather next week", "i like the weather",
                     "weather on friday", "what's the weather in paris on saturday", "will it rain the day after tomorrow"):
            self.assertIsNone(self.skill.claim(said), said)

    def test_a_city_you_name(self):
        self.assertTrue(self.say("what's the weather in paris").endswith("in Paris, feels like 1. Today: 2 to 6, 80 percent chance of rain."))
        self.assertTrue(self.say("will it rain in paris tomorrow").startswith("Tomorrow in Paris:"))
        self.assertEqual(self.say("what's the weather in atlantis"), "I couldn't find atlantis.")
        for said in ("is it going to rain in the afternoon", "what's the weather for today", "will it rain in five minutes",
                     "how's the weather in my city"):
            self.assertTrue(self.say(said).startswith("It's 4 degrees"), said)  # not a city
        self.assertTrue(self.say("how's the weather for tomorrow").startswith("Tomorrow in Stockholm"))
        self.assertIn("in Los Angeles", self.say("how's the weather in los angeles tonight"))
        self.assertTrue(self.say("will it rain in paris tomorrow morning").startswith("Tomorrow in Paris"))
        self.assertTrue(self.say("what's the weather for tonight").startswith("It's 4 degrees"))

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


if __name__ == "__main__":
    unittest.main()
