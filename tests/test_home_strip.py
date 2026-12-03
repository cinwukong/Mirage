"""The strip under the orb on the Home page: what skills offer for it (skillkit), and the page hearing about it (ui_web)."""
import sys
import tempfile
import shutil
import unittest
from collections import deque
from pathlib import Path
from types import SimpleNamespace as NS

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import skill_env  # noqa: E402
import skillkit  # noqa: E402
import skillstore  # noqa: E402
import ui_web  # noqa: E402
from test_skillkit import Env, add_skill  # noqa: E402

HOME = """
nan = float("nan")
class Skill:
    def __init__(self, mirage):
        self.m = mirage
        self.did = []
    def claim(self, text):
        return None
    def home(self):
        return {home}
    def action(self, name, payload):
        self.did.append((name, payload))
        return {{"say": "Okay.", "page": {{"items": []}}, "none": None}}[name]
"""
ROW = {"key": "t1", "title": "Pasta timer", "ends": 1000.5, "secs": 600, "cancel": "say"}


class HomeEnv(Env):
    def __init__(self):
        super().__init__()
        self.told = 0

    def home_changed(self):
        self.told += 1


class Base(unittest.TestCase):
    def setUp(self):
        self.dir, self.env, self.off = Path(tempfile.mkdtemp()), HomeEnv(), set()
        store = skillstore.Store(self.dir, lambda u: b"", "https://x/", "3.13.0")
        self.s = skillkit.SkillSet(store, self.env, off=lambda: self.off)

    def tearDown(self):
        self.s.unload()
        shutil.rmtree(self.dir, ignore_errors=True)

    def skill(self, sid, home, **manifest):
        add_skill(self.dir, sid, HOME.format(home=repr(home)), **manifest)
        self.s.load()
        return self.s.loaded[sid][1]


class HomeItems(Base):
    def test_what_a_skill_offers(self):
        rang = {"key": "g2", "icon": "bell", "title": "Bins", "sub": "Every Monday", "rang": True,
                "buttons": [{"action": "say", "label": "Snooze", "style": "primary"}, {"action": "none", "label": "Done"}]}
        ask = {"key": "r3", "icon": "repeat", "title": "Bins", "sub": "Monday",
               "ask": {"title": "Cancel?", "choices": [{"action": "say", "label": "All", "style": "danger"}]}}
        self.skill("calendar", {"items": [rang, ROW, ask], "more": {"label": "2 more", "page": "list"}}, pages=[{"id": "list", "title": "List"}])
        self.assertEqual(self.s.home(), [{"skill": "calendar", "items": [rang, ROW, ask], "more": {"label": "2 more", "page": "list"}}])

    def test_skills_with_nothing_arent_there(self):
        for n, home in enumerate(({"items": []}, {}, None, "text", 5, [], {"items": "no"}, {"items": [None, 3, {}, {"key": "x"}, {"title": "x"}]})):
            self.skill(f"s{n}", home)
        self.assertEqual(self.s.home(), [])

    def test_only_whats_known_gets_through(self):
        bad = {"key": "k" * 200, "title": "T" * 500 + "\n", "sub": ["list"], "icon": "<svg onload=x>", "html": "<b>", "rang": "yes", "ends": float("nan"),
               "secs": "600", "cancel": "do; evil()", "onclick": "x", "buttons": [{"action": "say", "label": "L" * 100, "style": "x y", "onclick": "x"},
                                                                                {"label": "no action"}, "text", {"action": "A B", "label": "x"}],
               "ask": {"title": 5, "choices": []}}
        self.skill("bad", {"items": [bad], "more": {"label": "x", "page": "not its own"}})
        row = self.s.home()[0]["items"][0]
        self.assertEqual(row, {"key": "k" * 80, "title": "T" * 119 + "…", "rang": True, "buttons": [{"action": "say", "label": "L" * 30}]})
        self.assertNotIn("more", self.s.home()[0])

    def test_odd_values(self):
        class Odd:
            def __str__(self):
                return "bell"
        row = skillkit.home_items({"items": [dict(ROW, icon=Odd(), cancel=" say ")]})[0]
        self.assertNotIn("icon", row)
        self.assertEqual(row["cancel"], "say")

    def test_not_too_many(self):
        self.skill("many", {"items": [dict(ROW, key=f"t{n}", buttons=[{"action": "say", "label": str(i)} for i in range(9)]) for n in range(50)]})
        items = self.s.home()[0]["items"]
        self.assertEqual((len(items), len(items[0]["buttons"])), (8, 3))

    def test_a_broken_skill_is_left_out(self):
        add_skill(self.dir, "broken", "class Skill:\n    def __init__(self, m): pass\n    def claim(self, t): pass\n    def home(self): 1/0\n")
        self.skill("good", {"items": [ROW]})
        self.assertEqual([x["skill"] for x in self.s.home()], ["good"])
        self.assertTrue(any("broken" in m for m in self.env.logs))
        for _ in range(5):
            self.s.home()
        self.assertEqual(sum("broken" in m for m in self.env.logs), 1)  # said once, not every time something changes

    def test_switched_off(self):
        self.skill("calendar", {"items": [ROW]})
        self.off.add("calendar")
        self.assertEqual(self.s.home(), [])
        self.assertEqual(self.s.home_action("calendar", "say", "t1"), "")

    def test_pressing_a_button(self):
        sk = self.skill("calendar", {"items": [ROW, {"key": "r1", "title": "x", "buttons": [{"action": "page", "label": "P"}],
                                                     "ask": {"title": "?", "choices": [{"action": "none", "label": "N"}]}}]})
        self.assertEqual(self.s.home_action("calendar", "say", "t1"), "Okay.")
        self.assertEqual(self.s.home_action("calendar", "page", "r1"), "")  # only words are shown
        self.assertEqual(self.s.home_action("calendar", "none", "r1"), "")
        self.assertEqual(sk.did, [("say", {"key": "t1"}), ("page", {"key": "r1"}), ("none", {"key": "r1"})])

    def test_only_what_it_offers_can_be_pressed(self):
        sk = self.skill("calendar", {"items": [ROW]})
        for sid, name, key in (("calendar", "page", "t1"), ("calendar", "say", "t2"), ("calendar", "", "t1"), ("other", "say", "t1"), (None, None, None)):
            self.assertEqual(self.s.home_action(sid, name, key), "", (sid, name, key))
        self.assertEqual(sk.did, [])

    def test_the_page_hears_of_changes(self):
        self.skill("calendar", {"items": [ROW]})
        self.assertGreater(self.env.told, 0)  # loaded
        n = self.env.told
        self.s._now.helpers["calendar"].home_changed()
        self.assertEqual(self.env.told, n + 1)
        self.s.unload()
        self.assertEqual((self.env.told, self.s.home()), (n + 2, []))

    def test_without_it(self):
        self.s.env = Env()  # (no home_changed)
        sk = self.skill("calendar", {"items": [ROW]})
        sk.m.home_changed()
        add_skill(self.dir, "plain", "class Skill:\n    def __init__(self, m): pass\n    def claim(self, t): pass\n")
        self.s.load()
        self.assertEqual([x["skill"] for x in self.s.home()], ["calendar"])


class ThePage(unittest.TestCase):
    def app(self, home):
        a = ui_web.App.__new__(ui_web.App)
        a.events, a.level, a.engine = deque(), None, NS(skillset=NS(home=lambda: home, home_action=lambda *x: "Okay." if x == ("c", "say", "t1") else ""))
        return a

    def test_it_gets_what_there_is_now_once(self):
        home = [{"skill": "c", "items": [ROW]}]
        a = self.app(home)
        self.assertEqual(a.drain(), [])
        for _ in range(5):
            a.on_engine_event("home", None)
        self.assertEqual(a.drain(), [["home", home]])
        self.assertEqual(a.drain(), [])

    def test_before_the_engine_is_there(self):
        a = self.app([])
        a.engine = None
        a.on_engine_event("home", None)
        self.assertEqual(a.drain(), [])

    def test_the_buttons(self):
        b = ui_web.Bridge(self.app([]))
        self.assertEqual(b.home_action("c", "say", "t1"), {"message": "Okay."})
        self.assertEqual(b.home_action("c", "other", "t1"), {"message": ""})

    def test_the_engine_passes_it_on(self):
        told = []
        skill_env.SkillEnv(NS(emit=lambda *a: told.append(a))).home_changed()
        self.assertEqual(told, [("home",)])


if __name__ == "__main__":
    unittest.main()
