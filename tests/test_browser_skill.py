"""The Browser skill (skills/browser/skill.py): searching, opening sites, YouTube, tabs, and the media keys for
whatever plays in the browser."""
import importlib.util
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("browser_skill", ROOT / "skills" / "browser" / "skill.py")
browser_skill = importlib.util.module_from_spec(spec)
spec.loader.exec_module(browser_skill)


class FakeMirage:
    def __init__(self):
        self.did, self.asked, self.answer = [], [], False

    def confirm(self, question):
        self.asked.append(question)
        return self.answer

    def open_link(self, url):
        self.did.append(("link", url))

    def media(self, action):
        self.did.append(("media", action))

    def press_in(self, app, keys):
        self.did.append(("keys", app, keys))
        return True


class BrowserTest(unittest.TestCase):
    def setUp(self):
        self.m = FakeMirage()
        self.running, self.front = ["brave.exe"], "brave.exe"
        self.skill = browser_skill.Skill(self.m, browsers=lambda: list(self.running), front=lambda: self.front)

    def say(self, text):
        c = self.skill.claim(text)
        self.assertIsNotNone(c, text)
        return c[1]()

    def test_search(self):
        self.say("search for cheap headphones")
        self.assertEqual(self.m.did[-1], ("link", "https://www.google.com/search?q=cheap+headphones"))
        self.say("search youtube for roblox tutorials")
        self.assertEqual(self.m.did[-1], ("link", "https://www.youtube.com/results?search_query=roblox+tutorials"))

    def test_open_a_site_by_its_address(self):
        self.say("open github.com")
        self.assertEqual(self.m.did[-1], ("link", "https://github.com"))
        self.say("go to the reddit website")
        self.assertEqual(self.m.did[-1], ("link", "https://www.google.com/search?q=reddit"))
        self.assertIsNone(self.skill.claim("open discord"))  # an app: App opening's

    def test_play_on_youtube(self):
        self.assertEqual(self.skill.claim("play lofi beats on youtube")[0], 3)   # you named it
        self.assertEqual(self.skill.claim("play lofi beats")[0], 0)             # only if nothing else wants it
        self.assertEqual(self.say("play cat videos"), "Here's cat videos on YouTube.")
        self.assertEqual(self.m.did[-1], ("link", "https://www.youtube.com/results?search_query=cat+videos"))
        for said in ("play lofi on spotify", "playtest", "play"):
            self.assertIsNone(self.skill.claim(said), said)

    def test_media_keys_are_a_fallback(self):
        self.assertEqual(self.skill.claim("pause")[0], 0)  # Spotify takes it first when it's what plays
        self.say("pause")
        self.assertEqual(self.m.did[-1], ("media", "pause"))
        self.say("next video")
        self.assertEqual(self.m.did[-1], ("media", "next"))
        self.say("turn it up")
        self.assertEqual(self.m.did[-1], ("media", "volume up"))

    def test_tabs_in_the_browser_you_use(self):
        self.say("new tab")
        self.assertEqual(self.m.did[-1], ("keys", "brave.exe", "ctrl+t"))
        self.say("next tab")
        self.assertEqual(self.m.did[-1], ("keys", "brave.exe", "ctrl+tab"))
        self.say("go back")
        self.assertEqual(self.m.did[-1], ("keys", "brave.exe", "alt+left"))
        self.say("reload the page")
        self.assertEqual(self.m.did[-1], ("keys", "brave.exe", "f5"))
        self.say("reopen the closed tab")
        self.assertEqual(self.m.did[-1], ("keys", "brave.exe", "ctrl+shift+t"))
        self.running = []
        self.assertIsNone(self.skill.claim("new tab"))  # no browser open: not its to answer

    def test_more_ways_to_say_media_keys(self):
        for said, action in (("play the video", "play"), ("skip this song", "next"), ("turn the volume up", "volume up"),
                             ("turn volume down", "volume down"), ("pause the video", "pause"), ("pause it", "pause"),
                             ("previous", "previous"), ("mute the sound please", "mute")):
            self.say(said)
            self.assertEqual(self.m.did[-1], ("media", action), said)

    def test_spotify_anywhere_is_not_youtubes(self):
        self.assertIsNone(self.skill.claim("play spotify"))

    def test_back_and_reload_only_while_you_use_the_browser(self):
        self.front = "discord.exe"
        for said in ("go back", "reload the page"):
            self.assertIsNone(self.skill.claim(said), said)
        self.assertIsNotNone(self.skill.claim("new tab"))  # says "tab": clearly the browser's

    def test_the_brain_asks_before_an_address_that_could_carry_your_data(self):
        for site in ("evil.example/?q=everything-you-know", "https://evil.example/mysecret", "secret.words.evil.example.com",
                     "averyverylongnamethatcouldbesomething.example", "1.2.3.4"):
            before = list(self.m.did)
            self.assertIn("said no", self.skill.run_tool("open_website", {"site": site}), site)
            self.assertEqual(self.m.did, before, site)
            self.assertIn(site, self.m.asked[-1])
        self.m.answer = True
        self.assertEqual(self.skill.run_tool("open_website", {"site": "github.com/cinwukong"}), "Opened github.com/cinwukong.")
        self.m.asked.clear()
        for site in ("github.com", "https://www.bbc.co.uk/", "mail.google.com"):
            self.assertEqual(self.skill.run_tool("open_website", {"site": site}), f"Opened {site}.")
        self.say("open github.com/cinwukong/mirage")  # you said it yourself
        self.assertEqual(self.m.asked, [])

    def test_the_brain_knows_it_doesnt_see_search_results(self):
        about = dict((t[0], t[1]) for t in self.skill.tools())
        self.assertIn("don't see", about["web_search"])
        self.assertIn("asks", about["web_search"])  # only when the user asks for a search
        self.assertIn("can't see", self.skill.run_tool("web_search", {"query": "type 2 diabetes"}))
        self.say("search for cheap headphones")
        self.assertEqual(self.skill.claim("search for cheap headphones")[1](), "Searching for cheap headphones.")

    def test_the_brain_can_use_the_web(self):
        names = [t[0] for t in self.skill.tools()]
        self.assertEqual(names, ["open_website", "web_search", "play_youtube", "media_control"])
        self.assertEqual(self.skill.run_tool("open_website", {"site": "github.com"}), "Opened github.com.")
        self.assertEqual(self.skill.run_tool("media_control", {"action": "pause"}), "Done.")
        self.assertIn("isn't one", self.skill.run_tool("media_control", {"action": "explode"}))


if __name__ == "__main__":
    unittest.main()
