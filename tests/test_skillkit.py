"""Running skills (skillkit.SkillSet): which skill owns a command (the one-owner rule), a skill asking you something,
the tools the brain is offered, suggestions, and what a skill may start."""
import json
import shutil
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import skillkit  # noqa: E402
import skillstore  # noqa: E402


def add_skill(folder, sid, code, **manifest):
    d = Path(folder) / sid
    d.mkdir(parents=True)
    (d / "skill.py").write_text(textwrap.dedent(code), encoding="utf-8")
    (d / "skill.json").write_text(json.dumps(dict({"id": sid, "name": sid.title()}, **manifest)), encoding="utf-8")
    (d / "installed.json").write_text(json.dumps({"id": sid, "name": sid.title(), "version": "1.0.0"}), encoding="utf-8")


# a skill that claims "<verb> <thing>" with a fixed score, and says what it did
CLAIMER = """
class Skill:
    def __init__(self, mirage):
        self.m = mirage
    def claim(self, text):
        if text.startswith("{verb} "):
            return {score}, lambda: "{sid} did " + text
"""


class Window:
    """An app's window, as Mirage hands it to a session."""
    def __init__(self):
        self.did, self.in_front = [], True

    def front(self):
        return self.in_front

    def keys(self, combo):
        self.did.append(("keys", combo))

    def type(self, text):
        self.did.append(("type", text))

    def title(self):
        return "a title"

    def picture(self):
        return "a picture"

    def look(self, question):
        return "an answer"

    def done(self, stay):
        self.did.append(("done", stay))


class Env:
    """What Mirage gives skills, recorded."""
    def __init__(self):
        self.said, self.started, self.links, self.logs = [], [], [], []
        self.front = ""

    def say(self, text):
        self.said.append(text)

    def start(self, target):
        self.started.append(target)

    def open_link(self, url):
        self.links.append(url)

    def choose(self, prompt, options):
        return options[0] if options else None

    def log(self, msg):
        self.logs.append(msg)

    def foreground(self):
        return self.front

    cfg = {}
    pressed = []

    def config(self, key):
        return self.cfg.get(key)

    def media(self, action):
        self.pressed.append(("media", action))

    def press_in(self, app, keys):
        self.pressed.append((app, keys))
        return True

    window = None
    private = []

    def say_private(self, text):
        self.private.append(text)

    def is_open(self, app):
        return self.window is not None

    def work_in(self, app):
        return self.window

    rang = []
    taken = []

    def taken_over(self, key):
        self.taken.append(key)

    def alarm(self, text):
        self.rang.append(text)

    pc_calls = []

    def pc(self, action, args):
        self.pc_calls.append((action, args))
        return "did " + action


class SkillSetTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.env = Env()
        self.store = skillstore.Store(self.dir, lambda url: b"", "https://example.test/", "3.2.0")

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def skills(self, off=()):
        s = skillkit.SkillSet(self.store, self.env, off=lambda: set(off))
        s.load()
        return s

    def test_the_skill_that_claims_a_command_carries_it_out(self):
        add_skill(self.dir, "apps", CLAIMER.format(verb="open", score=2, sid="apps"))
        s = self.skills()
        self.assertEqual(s.handle("open discord"), "apps did open discord")
        self.assertIsNone(s.handle("what time is it"))

    def test_the_surest_claim_wins(self):
        add_skill(self.dir, "apps", CLAIMER.format(verb="play", score=1, sid="apps"))
        add_skill(self.dir, "spotify", CLAIMER.format(verb="play", score=2, sid="spotify"))
        self.assertEqual(self.skills().handle("play lofi"), "spotify did play lofi")

    def test_on_a_tie_the_app_you_named_wins_then_the_app_in_front(self):
        add_skill(self.dir, "spotify", CLAIMER.format(verb="pause", score=2, sid="spotify"), names=["spotify"], apps=["spotify.exe"])
        add_skill(self.dir, "browser", CLAIMER.format(verb="pause", score=2, sid="browser"), names=["browser", "youtube"], apps=["chrome.exe"])
        s = self.skills()
        self.assertEqual(s.handle("pause youtube"), "browser did pause youtube")
        self.env.front = "spotify.exe"
        self.assertEqual(s.handle("pause it"), "spotify did pause it")

    def test_the_app_you_named_wins_even_over_a_surer_skill(self):
        add_skill(self.dir, "spotify", CLAIMER.format(verb="play", score=1, sid="spotify"), names=["spotify"])
        add_skill(self.dir, "apps", CLAIMER.format(verb="play", score=3, sid="apps"))
        self.assertEqual(self.skills().handle("play lofi on spotify"), "spotify did play lofi on spotify")

    def test_an_app_or_game_named_exactly_counts_as_named(self):
        add_skill(self.dir, "spotify", CLAIMER.format(verb="play", score=1, sid="spotify"), apps=["spotify.exe"])
        add_skill(self.dir, "apps", CLAIMER.format(verb="play", score=3, sid="apps"))
        self.env.front = "spotify.exe"
        self.assertEqual(self.skills().handle("play aim lab"), "apps did play aim lab")  # the game you named

    def test_the_app_in_front_beats_a_surer_claim_when_nothing_was_named(self):
        add_skill(self.dir, "spotify", CLAIMER.format(verb="pause", score=1, sid="spotify"), apps=["spotify.exe"])
        add_skill(self.dir, "browser", CLAIMER.format(verb="pause", score=2, sid="browser"), apps=["chrome.exe"])
        self.env.front = "spotify.exe"
        self.assertEqual(self.skills().handle("pause the music"), "spotify did pause the music")

    def test_a_skill_takes_over_its_settings_from_mirage_once(self):
        self.env.cfg = {"spotify_playlists": {"chill": "https://open.spotify.com/playlist/x"}}
        add_skill(self.dir, "spotify", CLAIMER.format(verb="play", score=1, sid="spotify"),
                  imports={"playlists": "spotify_playlists"})
        self.skills()
        saved = self.dir / "_data" / "spotify" / "settings.json"
        self.assertIn("chill", saved.read_text(encoding="utf-8"))
        self.env.cfg = {"spotify_playlists": {"other": "y"}}
        self.skills()
        self.assertNotIn("other", saved.read_text(encoding="utf-8"))  # only the first time
        self.assertEqual(self.env.taken, ["spotify_playlists"])  # Mirage is told, so it never hands it over again

    def test_only_settings_meant_for_skills_can_be_taken_over(self):
        self.env.cfg = {"anthropic_api_key": "sk-secret"}
        add_skill(self.dir, "spotify", CLAIMER.format(verb="play", score=1, sid="spotify"),
                  imports={"key": "anthropic_api_key"})
        self.skills()
        saved = self.dir / "_data" / "spotify" / "settings.json"
        self.assertFalse(saved.exists() and "sk-secret" in saved.read_text(encoding="utf-8"))

    def window_helpers(self):
        add_skill(self.dir, "discord", CLAIMER.format(verb="dm", score=1, sid="discord"), apps=["discord.exe"])
        self.env.window = Window()
        return self.skills()._now.helpers["discord"], self.env.window

    def test_working_in_the_skills_own_window(self):
        h, w = self.window_helpers()
        with h.work_in("Discord.exe") as s:
            s.keys("ctrl+k")
            s.type("@bob")
            self.assertEqual(s.title(), "a title")
        self.assertEqual(w.did, [("keys", "ctrl+k"), ("type", "@bob"), ("done", False)])
        with h.work_in("discord.exe", stay=True):
            pass
        self.assertEqual(w.did[-1], ("done", True))
        self.assertTrue(h.is_open("discord.exe"))
        for bad in ("notepad.exe", "", "discord.exe --x"):
            with self.assertRaises(ValueError):
                with h.work_in(bad):
                    pass
            with self.assertRaises(ValueError):
                h.is_open(bad)
        self.env.window = None
        with h.work_in("discord.exe") as s:
            self.assertIsNone(s)  # not open

    def test_a_window_session_only_types_plain_single_lines(self):
        h, w = self.window_helpers()
        with h.work_in("discord.exe") as s:
            for bad in ("two\nlines", "tab\there", "bell\x07", "a\u2028b", "x" * 501, ""):
                with self.assertRaises(ValueError):
                    s.type(bad)
            for bad in ("win+r", "ctrl+", "ctrl+shift+alt+k+l+m"):
                with self.assertRaises(ValueError):
                    s.keys(bad)
        self.assertEqual(w.did, [("done", False)])

    def test_nothing_reaches_another_window(self):
        h, w = self.window_helpers()
        with self.assertRaises(skillkit.AppGone):
            with h.work_in("discord.exe") as s:
                w.in_front = False
                s.type("hello")
        self.assertEqual(w.did, [("done", False)])  # put back, whatever happened
        w.in_front = True
        with h.work_in("discord.exe") as s:
            w.in_front = False
            for call in (lambda: s.keys("enter"), s.title, s.picture, lambda: s.look("what?")):
                self.assertRaises(skillkit.AppGone, call)

    def test_a_skill_can_ask_yes_or_no_out_loud(self):
        h, _ = self.window_helpers()
        self.env.confirm = lambda q: q == "Should I?"
        self.assertTrue(h.confirm("Should I?"))
        self.assertFalse(h.confirm("x" * 999))

    def test_a_skill_gets_the_words_as_you_said_them(self):
        add_skill(self.dir, "apps", """
            class Skill:
                def __init__(self, m):
                    self.m = m
                def claim(self, text):
                    if text.startswith("write "):
                        return 2, lambda: self.m.said(text[6:])
                    if text == "ask":
                        return 2, lambda: self.m.ask("What?", lambda t: self.m.said(t))
        """)
        s = self.skills()
        self.assertEqual(s.handle("Write  Emma likes Åre"), "Emma likes Åre")
        s.handle("ask")
        self.assertEqual(s.handle("Dear Bob"), "Dear Bob")
        self.assertEqual(s.said("something nobody said"), "something nobody said")

    def test_the_old_skill_stops_before_the_new_one_starts(self):
        add_skill(self.dir, "calendar", """
            import json
            from pathlib import Path
            class Skill:
                def __init__(self, m):
                    self.m = m
                    self.note("start")
                def note(self, what):
                    p = Path(self.m.data_dir) / "order.json"
                    old = json.loads(p.read_text()) if p.exists() else []
                    p.write_text(json.dumps(old + [what]))
                def stop(self):
                    self.note("stop")
                def claim(self, text):
                    return None
        """)
        s = self.skills()
        one = s._now.helpers["calendar"].settings
        one.set("n", 1)
        s.load()
        order = json.loads((self.dir / "_data" / "calendar" / "order.json").read_text())
        self.assertEqual(order, ["start", "stop", "start"])
        self.assertIs(s._now.helpers["calendar"].settings, one)  # the same settings, so nothing saved meanwhile is lost
        shutil.rmtree(self.dir / "_data" / "calendar")  # removed with its data: added again, it starts from nothing
        s.load()
        self.assertIsNone(s._now.helpers["calendar"].settings.get("n"))

    def test_a_question_survives_a_reload(self):
        add_skill(self.dir, "apps", """
            class Skill:
                def __init__(self, m):
                    self.m = m
                def claim(self, text):
                    if text == "ask":
                        return 2, lambda: self.m.ask("What?", lambda t: "you said " + t)
        """)
        s = self.skills()
        s.handle("ask")
        s.load()  # another skill was added meanwhile
        self.assertTrue(s.waiting())
        self.assertEqual(s.handle("yes"), "you said yes")
        s.handle("ask")
        shutil.rmtree(self.dir / "apps")
        s.load()  # the one that asked was removed
        self.assertFalse(s.waiting())

    def test_what_a_command_needs_is_told_for_certain_when_its_one_of_the_skills_phrases(self):
        about = {"name": "Calendar", "suggest_for": [r"\btimers?\b"], "phrases": ["set a timer for <time>", "remind me <when> to <what>"]}
        catalog = [dict(about, id="calendar")]
        s = self.skills()
        for said in ("set a timer for 1 minute", "please set a timer for 1 minute", "Remind me tomorrow at 9 to call Mom"):
            self.assertEqual(s.needs(said, catalog), ("Calendar", "add", True), said)
        self.assertEqual(s.needs("what's a good egg timer to buy", catalog), ("Calendar", "add", False))
        self.assertIsNone(s.needs("tell me a joke", catalog))
        add_skill(self.dir, "calendar", CLAIMER.format(verb="remind", score=1, sid="calendar"), **about)
        self.assertIsNone(self.skills().needs("set a timer for 1 minute", catalog))  # it's on
        off = skillkit.SkillSet(self.store, self.env, off=lambda: {"calendar"})
        off.load()
        self.assertEqual(off.needs("set a timer for 1 minute", catalog), ("Calendar", "switch on", True))
        self.assertEqual(off.needs("set a timer for 1 minute", []), ("Calendar", "switch on", True))  # offline too

    def test_a_skill_says_what_of_yours_it_keeps(self):
        add_skill(self.dir, "calendar", CLAIMER.format(verb="remind", score=1, sid="calendar"), owns="your to-dos")
        self.assertEqual(self.skills().info()[0]["owns"], "your to-dos")
        off = skillkit.SkillSet(self.store, self.env, off=lambda: {"calendar"})  # switched off: still asked about on removal
        off.load()
        self.assertEqual(off.info()[0]["owns"], "your to-dos")
        (self.dir / "calendar" / "skill.py").write_text("this is broken(", encoding="utf-8")  # or it can't start
        self.assertEqual(self.skills().info()[0]["owns"], "your to-dos")

    def test_something_private_is_said_without_being_kept(self):
        h, _ = self.window_helpers()
        self.env.private = []
        h.say_private("bob says hi")
        self.assertEqual((self.env.private, self.env.said), (["bob says hi"], []))

    def test_a_skill_can_ring_an_alarm(self):
        add_skill(self.dir, "calendar", CLAIMER.format(verb="remind", score=1, sid="calendar"))
        h = self.skills()._now.helpers["calendar"]
        self.env.rang = []
        h.alarm("Your  pasta timer\nis done.")
        h.alarm("   ")
        self.assertEqual(self.env.rang, ["Your pasta timer is done."])  # one line; nothing for nothing

    def test_keys_only_in_the_skills_own_app_and_never_the_windows_key(self):
        add_skill(self.dir, "spotify", CLAIMER.format(verb="play", score=1, sid="spotify"), apps=["spotify.exe"])
        h = self.skills()._now.helpers["spotify"]
        for bad in (lambda: h.press_in("chrome.exe", "ctrl+t"), lambda: h.press_in("spotify.exe", "win+r"),
                    lambda: h.press_in("spotify.exe", "ctrl+windows+d")):
            with self.assertRaises(ValueError):
                bad()

    def test_the_screen_and_windows_only_for_a_skill_allowed_them(self):
        add_skill(self.dir, "screen", CLAIMER.format(verb="snap", score=2, sid="screen"), pc=True)
        add_skill(self.dir, "other", CLAIMER.format(verb="x", score=2, sid="other"))
        s = self.skills()
        self.env.pc_calls = []
        self.assertEqual(s._now.helpers["screen"].pc("window", how="left", name="chrome"), "did window")
        self.assertEqual(self.env.pc_calls, [("window", {"how": "left", "name": "chrome"})])
        for bad in (lambda: s._now.helpers["other"].pc("lock"),                          # not its job
                    lambda: s._now.helpers["screen"].pc("format_disk"),                  # not a thing
                    lambda: s._now.helpers["screen"].pc("window", how="explode", name="x")):
            with self.assertRaises(ValueError):
                bad()
        self.assertTrue(s.active("screen"))
        self.assertFalse(self.skills(off=["screen"]).active("screen"))

    def test_media_keys_and_keys_in_an_app_and_nothing_else(self):
        add_skill(self.dir, "spotify", CLAIMER.format(verb="play", score=1, sid="spotify"), apps=["spotify.exe"])
        h = self.skills()._now.helpers["spotify"]
        self.env.pressed.clear()
        h.media("pause")
        self.assertTrue(h.press_in("Spotify.exe", "ctrl+s"))
        self.assertEqual(self.env.pressed, [("media", "pause"), ("spotify.exe", "ctrl+s")])
        for bad in (lambda: h.media("explode"), lambda: h.press_in("cmd /c calc", "x"),
                    lambda: h.press_in("spotify.exe", "ctrl+s & calc"), lambda: h.press_in("spotify", "ctrl+s")):
            with self.assertRaises(ValueError):
                bad()

    def test_a_reload_while_a_command_runs_never_mixes_two_sets(self):
        add_skill(self.dir, "apps", CLAIMER.format(verb="open", score=2, sid="apps"))
        s = self.skills()
        before = s._now
        s.load()
        self.assertIsNot(s._now, before)            # replaced whole ...
        self.assertEqual(sorted(before.skills), ["apps"])  # ... and the old set is left as it was for whoever has it
        self.assertEqual(s.page("nope", "apps")["items"], [])  # a page of a skill that isn't there says so

    def test_a_claim_of_0_only_counts_when_no_other_skill_wants_it(self):
        add_skill(self.dir, "browser", CLAIMER.format(verb="play", score=0, sid="browser"), apps=["brave.exe"])
        self.assertEqual(self.skills().handle("play lofi"), "browser did play lofi")  # alone: it's the one
        add_skill(self.dir, "spotify", CLAIMER.format(verb="play", score=1, sid="spotify"))
        self.env.front = "brave.exe"
        self.assertEqual(self.skills().handle("play lofi"), "spotify did play lofi")  # even with the browser in front

    def test_otherwise_mirage_asks_once_and_remembers(self):
        add_skill(self.dir, "spotify", CLAIMER.format(verb="pause", score=2, sid="spotify"))
        add_skill(self.dir, "browser", CLAIMER.format(verb="pause", score=2, sid="browser"))
        s = self.skills()
        question = s.handle("pause the music")
        self.assertIn("Spotify", question)
        self.assertIn("Browser", question)
        self.assertEqual(s.handle("browser"), "browser did pause the music")
        self.assertEqual(self.skills().handle("pause the video"), "browser did pause the video")  # remembered, after a restart too

    def test_a_skill_can_ask_you_something(self):
        add_skill(self.dir, "apps", """
        class Skill:
            def __init__(self, mirage):
                self.m = mirage
            def claim(self, text):
                if text == "open minecraft":
                    return 2, lambda: self.m.ask("Minecraft or Minecraft Launcher?", lambda answer: "Opening " + answer)
        """)
        s = self.skills()
        self.assertEqual(s.handle("open minecraft"), "Minecraft or Minecraft Launcher?")
        self.assertTrue(s.waiting())
        self.assertEqual(s.handle("the launcher"), "Opening the launcher")
        self.assertFalse(s.waiting())
        s.handle("open minecraft")
        s.forget_question()  # "never mind"
        self.assertIsNone(s.handle("the launcher"))

    def test_a_skill_that_breaks_doesnt_break_mirage(self):
        add_skill(self.dir, "apps", """
        class Skill:
            def __init__(self, mirage):
                pass
            def claim(self, text):
                return 2, lambda: 1 / 0
        """)
        add_skill(self.dir, "broken", "this is not python")
        s = self.skills()
        self.assertIn("went wrong", s.handle("open discord"))
        self.assertIn("broken", [k for k, v in s.problems().items()])
        self.assertTrue(self.env.logs)

    def test_a_switched_off_skill_isnt_asked(self):
        add_skill(self.dir, "apps", CLAIMER.format(verb="open", score=2, sid="apps"))
        self.assertIsNone(self.skills(off=["apps"]).handle("open discord"))

    def test_a_switched_off_skills_code_doesnt_even_run(self):
        add_skill(self.dir, "apps", "raise SystemExit('should not run')")
        s = self.skills(off=["apps"])
        self.assertEqual((s.loaded, s.problems()), ({}, {}))
        self.assertFalse(s.info()[0]["on"])

    def test_the_brain_sees_a_skills_tools_only_when_its_app_is_named_or_in_front(self):
        tools = """
        class Skill:
            def __init__(self, mirage):
                pass
            def claim(self, text):
                return None
            def tools(self):
                return [("{name}", "Does it.", {{"x": str}})]
            def run_tool(self, name, args):
                return "ran " + name + " " + args["x"]
        """
        add_skill(self.dir, "spotify", tools.format(name="spotify_play"), names=["spotify"], apps=["spotify.exe"])
        add_skill(self.dir, "apps", tools.format(name="open_app"), always_tools=True)
        s = self.skills()
        self.assertEqual([t[0] for t in s.tools("what's the weather")], ["open_app"])
        self.assertEqual(sorted(t[0] for t in s.tools("play something on spotify")), ["open_app", "spotify_play"])
        self.env.front = "Spotify.exe"
        self.assertIn("spotify_play", [t[0] for t in s.tools("next one")])
        self.assertEqual(s.run_tool("spotify_play", {"x": "lofi"}), "ran spotify_play lofi")
        self.assertIsNone(s.run_tool("nobody_has_this", {}))

    def test_a_skill_you_havent_added_is_suggested_for_what_it_does(self):
        catalog = [{"id": "apps", "name": "App opening", "suggest_for": [r"^(?:open|launch) .+"]},
                   {"id": "weather", "name": "Weather", "suggest_for": [r"\bweather\b"]}]
        s = self.skills()
        self.assertEqual(s.suggest("open discord", catalog), "App opening")
        self.assertIsNone(s.suggest("tell me a joke", catalog))
        add_skill(self.dir, "apps", CLAIMER.format(verb="open", score=2, sid="apps"))
        self.assertIsNone(self.skills().suggest("open discord", catalog))  # already added


class LaunchTargetTest(unittest.TestCase):
    def test_what_a_skill_may_start(self):
        ok = ["shell:AppsFolder\\SpotifyAB.SpotifyMusic_zpdnekdrzrea0!Spotify",
              "shell:AppsFolder\\Microsoft.WindowsCalculator_8wekyb3d8bbwe!App",
              "steam://rungameid/730",
              "com.epicgames.launcher://apps/fn%3A4fe75bbc5a674f4f9b356b5c90567da5%3AFortnite?action=launch&silent=true",
              # real Start-menu app IDs: a known-folder path, a desktop app's own id, a folder on a drive
              "shell:AppsFolder\\{6D809377-6AF0-444B-8957-A3773F02200E}\\obs-studio\\bin\\64bit\\obs64.exe",
              "shell:AppsFolder\\com.squirrel.Discord.Discord",
              "shell:AppsFolder\\C:\\Users\\me\\AppData\\Local\\Roblox\\Versions\\version-8d7a1009c17e4ff8\\",
              "shell:AppsFolder\\Microsoft.Office.WINWORD.EXE.15"]
        bad = ["cmd /c del *", "steam://rungameid/730;calc", "shell:AppsFolder\\..\\..\\cmd.exe", "file:///C:/x.bat",
               "https://example.com", "\\\\server\\share\\run.exe", "com.epicgames.launcher://apps/x?action=install",
               "shell:AppsFolder\\roblox-player://1+foo/:bar+launchmode:app", "shell:AppsFolder\\\\\\server\\x.exe",
               "shell:AppsFolder\\x\" & calc",
               "shell:AppsFolder\\C:\\Users\\Public\\x\\evil.hta"]  # a drive path is only a program or an app's folder
        for t in ok:
            self.assertTrue(skillkit.launch_target_ok(t), t)
        for t in bad:
            self.assertFalse(skillkit.launch_target_ok(t), t)


if __name__ == "__main__":
    unittest.main()
