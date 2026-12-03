"""The App opening skill (skills/apps/skill.py): cleaning up what you said, finding the app (even misheard, in another
language, by its initials or your nickname), asking once when two fit, games by "play", and its tool and page."""
import importlib.util
import shutil
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import skillkit  # noqa: E402

spec = importlib.util.spec_from_file_location("app_opening", ROOT / "skills" / "apps" / "skill.py")
app_opening = importlib.util.module_from_spec(spec)
spec.loader.exec_module(app_opening)


def app(name, appid, game=False):
    return app_opening.start_app(name, appid, game)


# shaped like a real Swedish Windows Start menu
APPS = [
    app("Discord", "com.squirrel.Discord.Discord"),
    app("Discord PTB", "com.squirrel.DiscordPTB.DiscordPTB"),
    app("Anteckningar", "Microsoft.WindowsNotepad_8wekyb3d8bbwe!App"),
    app("Kalkylatorn med graffunktion", "Microsoft.WindowsCalculator_8wekyb3d8bbwe!App"),
    app("Visual Studio Code", "Microsoft.VisualStudioCode"),
    app("Visual Studio 2022", "VisualStudio.e94b5496"),
    app("Microsoft Teams", "MSTeams_8wekyb3d8bbwe!MSTeams"),
    app("Microsoft Teams", "MicrosoftTeams_8wekyb3d8bbwe!MicrosoftTeams"),  # the old and the new one, as on real PCs
    app("Minecraft Launcher", "Microsoft.4297127D64EC6_8wekyb3d8bbwe!Minecraft"),
    app("Aim Lab", "steam://rungameid/714010", game=True),
    app("Spotify", "SpotifyAB.SpotifyMusic_zpdnekdrzrea0!Spotify"),
]


class Fake:
    """The helpers, recorded."""
    def __init__(self, folder):
        self.data_dir = Path(folder)
        self.settings = skillkit.Settings(self.data_dir / "settings.json")
        self.started, self.pending = [], None
        self.pick = None

    def start(self, target):
        if not skillkit.launch_target_ok(target):
            raise ValueError(target)
        self.started.append(target)

    def ask(self, question, on_answer):
        self.pending = on_answer
        return question

    def choose(self, prompt, options):
        return self.pick

    def log(self, msg):
        pass


class Cleaning(unittest.TestCase):
    def test_filler_goes(self):
        self.assertEqual(app_opening.clean("uhh discord or something"), "discord")
        self.assertEqual(app_opening.clean("the minecraft launcher for me please"), "minecraft launcher")


class Matching(unittest.TestCase):
    def best(self, said, nicknames=None):
        found = app_opening.match(app_opening.clean(said), APPS, nicknames or {})
        return found[0][1]["name"] if found else None

    def test_the_name_you_say(self):
        self.assertEqual(self.best("discord"), "Discord")
        self.assertEqual(self.best("aimlab"), "Aim Lab")

    def test_an_app_shown_in_another_language(self):
        self.assertEqual(self.best("notepad"), "Anteckningar")
        self.assertEqual(self.best("calculator"), "Kalkylatorn med graffunktion")

    def test_a_misheard_name(self):
        self.assertEqual(self.best("this cord"), "Discord")

    def test_initials(self):
        self.assertEqual(self.best("vs code"), "Visual Studio Code")

    def test_your_nickname(self):
        key = next(a["key"] for a in APPS if a["name"] == "Minecraft Launcher")
        self.assertEqual(self.best("mc", {key: "mc"}), "Minecraft Launcher")

    def test_nothing_close_enough_is_nothing(self):
        self.assertIsNone(self.best("steam"))  # not Teams
        self.assertIsNone(self.best("timer 5 minutes"))


class SkillTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.m = Fake(self.dir)
        self.scans = []
        self.skill = app_opening.Skill(self.m, scan=self.scan, background=False)

    def scan(self):
        self.scans.append(1)
        return list(APPS)

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def run_claim(self, text):
        c = self.skill.claim(text)
        return None if c is None else c[1]()

    def test_an_unknown_name_doesnt_wait_for_a_scan(self):
        """Nobody waits: the command goes to others at once, and the scan finds a new app for next time."""
        go, started = threading.Event(), threading.Event()
        new = dict(APPS[0], key="new", name="Brand New Thing", target="steam://rungameid/7", words=[])

        def slow():
            started.set()
            go.wait(5)
            return list(APPS) + [new]
        self.skill._scan, self.skill.scanned_at = slow, 0
        t = time.time()
        self.assertIsNone(self.skill.claim("open brand new thing"))
        self.assertLess(time.time() - t, 0.5)
        self.assertTrue(started.wait(2))
        self.assertIsNone(self.skill.claim("open brand new thing"))  # still looking: not a second scan
        self.assertEqual(self.run_claim("open discord"), "Opening Discord.")  # the list it has works meanwhile
        go.set()
        self.skill.wait_for_scan(5)
        self.assertEqual(self.run_claim("open brand new thing"), "Opening Brand New Thing.")

    def test_scans_at_most_once_a_minute(self):
        scans = len(self.scans)
        for _ in range(3):
            self.assertIsNone(self.skill.claim("open qwertyuiop"))
        self.skill.wait_for_scan(5)
        self.assertEqual(len(self.scans), scans)  # scanned a moment ago
        self.skill.scanned_at = time.time() - 3700  # an hour old: looks again by itself, also when the name is known
        self.run_claim("open discord")
        self.skill.wait_for_scan(5)
        self.assertEqual(len(self.scans), scans + 1)

    def test_the_very_first_scan_is_waited_for_when_you_ask(self):
        go = threading.Event()

        def slow():
            go.wait(5)
            return list(APPS)
        fresh = app_opening.Skill(Fake(Path(tempfile.mkdtemp())), scan=slow, background=True)
        t = time.time()
        c = fresh.claim("open discord")
        self.assertLess(time.time() - t, 0.5)  # the claim itself never waits
        go.set()
        self.assertEqual(c[1](), "Opening Discord.")
        c = fresh.claim("open discord")
        self.assertEqual(c[0], 3)

    def test_the_first_scan_found_nothing_by_that_name(self):
        fresh = app_opening.Skill(Fake(Path(tempfile.mkdtemp())), scan=lambda: (time.sleep(0.2), list(APPS))[1], background=True)
        c = fresh.claim("open qwertyuiop")
        self.assertEqual(c[0], 0)  # if anyone else wants it, it's theirs
        self.assertEqual(c[1](), "I couldn't find qwertyuiop on this PC.")

    def test_a_fresh_list_isnt_scanned_again_at_every_start(self):
        app_opening.Skill(self.m, scan=self.scan, background=True).wait_for_scan(5)
        self.assertEqual(len(self.scans), 1)  # setUp's, a moment ago

    def test_the_brain_may_wait_for_a_scan(self):
        new = dict(APPS[0], key="new", name="Brand New Thing", target="steam://rungameid/7", words=[])
        self.skill._scan, self.skill.scanned_at = lambda: list(APPS) + [new], 0
        self.assertEqual(self.skill.run_tool("open_app", {"name": "brand new thing"}), "Opened Brand New Thing.")

    def test_open_starts_the_app(self):
        self.assertEqual(self.run_claim("open uhh discord or something"), "Opening Discord.")
        self.assertEqual(self.m.started, ["shell:AppsFolder\\com.squirrel.Discord.Discord"])
        self.assertEqual(self.skill.claim("open discord")[0], 3)  # sure: the exact name

    def test_two_that_fit_are_asked_about_once(self):
        question = self.run_claim("open teams")
        self.assertIn("2 called Microsoft Teams", question)
        self.assertEqual(self.m.pending("the second one"), "Opening Microsoft Teams.")
        self.assertEqual(self.m.started[-1], "shell:AppsFolder\\MicrosoftTeams_8wekyb3d8bbwe!MicrosoftTeams")
        self.m.started.clear()
        self.assertEqual(self.run_claim("open teams"), "Opening Microsoft Teams.")  # remembered: no question
        self.assertEqual(self.m.started, ["shell:AppsFolder\\MicrosoftTeams_8wekyb3d8bbwe!MicrosoftTeams"])

    def test_visual_studio_is_visual_studio(self):
        self.assertEqual(self.run_claim("launch visual studio"), "Opening Visual Studio 2022.")

    def test_an_answer_names_the_one_you_mean(self):
        vs = [a for a in APPS if a["name"].startswith("Visual Studio")]
        self.assertEqual(app_opening.pick("the code one", vs)["name"], "Visual Studio Code")
        self.assertEqual(app_opening.pick("the first", vs)["name"], vs[0]["name"])
        self.assertIsNone(app_opening.pick("hmm", vs))

    def test_play_opens_a_game_and_leaves_songs_alone(self):
        self.assertEqual(self.run_claim("play aim lab"), "Opening Aim Lab.")
        self.assertEqual(self.m.started[-1], "steam://rungameid/714010")
        self.assertIsNone(self.skill.claim("play lofi beats"))
        self.assertIsNone(self.skill.claim("play spotify"))  # an app, not a game: that's the music

    def test_play_a_game_described_lets_the_brain_pick(self):
        self.m.pick = "Aim Lab"
        self.assertEqual(self.run_claim("play that shooting practice game"), "Opening Aim Lab.")

    def test_not_for_websites_tabs_or_timers(self):
        for text in ("open youtube.com", "open a new tab", "start a timer for 5 minutes", "open"):
            self.assertIsNone(self.skill.claim(text), text)

    def test_an_app_installed_since_the_last_scan_is_found(self):
        self.skill.apps = [a for a in APPS if a["name"] != "Spotify"]
        self.skill.scanned_at = 0
        self.assertIsNone(self.skill.claim("open spotify"))  # looks for it in the background...
        self.skill.wait_for_scan(5)
        self.assertEqual(self.run_claim("open spotify"), "Opening Spotify.")  # ... and has it the next time

    def test_the_brain_can_open_apps(self):
        [(name, _, _), *_] = self.skill.tools()
        self.assertEqual(name, "open_app")
        self.assertEqual(self.skill.run_tool("open_app", {"name": "notepad"}), "Opened Anteckningar.")
        self.assertIn("No app called", self.skill.run_tool("open_app", {"name": "photoshop"}))

    def test_an_app_named_with_filler_words_is_found(self):
        self.skill.apps = APPS + [app("Something", "Vendor.Something")]
        self.assertEqual(self.run_claim("open something"), "Opening Something.")

    def test_the_apps_page_sets_nicknames(self):
        page = self.skill.page("apps")
        mc = next(i for i in page["items"] if i["title"] == "Minecraft Launcher")
        self.skill.action("nickname", {"key": mc["key"], "value": "MC"})
        self.assertEqual(self.run_claim("open mc"), "Opening Minecraft Launcher.")


class InstalledPrograms(unittest.TestCase):
    def test_programs_without_a_start_menu_entry_come_from_windows_list_of_installed_programs(self):
        d = Path(tempfile.mkdtemp())
        try:
            for name in ("Tool.exe", "unins000.exe", "Game.exe"):
                (d / name).write_bytes(b"MZ")
            entries = [
                {"DisplayName": "Handy Tool", "DisplayIcon": f'"{d / "Tool.exe"}",0'},
                {"DisplayName": "Handy Tool Updater", "DisplayIcon": str(d / "Tool.exe")},       # an update, not an app
                {"DisplayName": "Old Thing", "DisplayIcon": str(d / "unins000.exe")},            # its uninstaller
                {"DisplayName": "Gone", "DisplayIcon": str(d / "missing.exe")},                  # not there any more
                {"DisplayName": "Hidden Part", "DisplayIcon": str(d / "Game.exe"), "SystemComponent": 1},
                {"DisplayName": "Microsoft Visual C++ 2015 Redistributable", "DisplayIcon": str(d / "Game.exe")},
            ]
            found = app_opening.installed_programs(entries)
            self.assertEqual([(a["name"], a["target"]) for a in found], [("Handy Tool", str(d / "Tool.exe"))])
            self.assertTrue(skillkit.launch_target_ok(found[0]["target"]))
        finally:
            shutil.rmtree(d, ignore_errors=True)


class Sources(unittest.TestCase):
    def test_steam_and_epic_games_are_read_from_their_files(self):
        d = Path(tempfile.mkdtemp())
        try:
            (d / "appmanifest_714010.acf").write_text('"AppState"\n{\n\t"appid"\t\t"714010"\n\t"name"\t\t"Aim Lab"\n}\n')
            (d / "appmanifest_228980.acf").write_text('"AppState"\n{\n\t"appid"\t\t"228980"\n\t"name"\t\t"Steamworks Common Redistributables"\n}\n')
            games = app_opening.steam_games([d])
            self.assertEqual([(g["name"], g["target"], g["game"]) for g in games], [("Aim Lab", "steam://rungameid/714010", True)])
            (d / "x.item").write_text('{"DisplayName": "Fortnite", "AppName": "Fortnite", "CatalogNamespace": "fn", '
                                      '"CatalogItemId": "4fe75bbc5a674f4f9b356b5c90567da5", "bIsIncompleteInstall": false}')
            [g] = app_opening.epic_games(d)
            self.assertEqual(g["name"], "Fortnite")
            self.assertTrue(skillkit.launch_target_ok(g["target"]))
        finally:
            shutil.rmtree(d, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
