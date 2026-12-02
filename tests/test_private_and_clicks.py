"""What Mirage keeps as sound on disk, what the help report leaves out, and when the brain's clicks are asked about."""
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as NS

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import diagnostics  # noqa: E402
import pc  # noqa: E402
import speech  # noqa: E402


class SpokenLines(unittest.TestCase):
    def setUp(self):
        import numpy as np
        self.dir, self.real = Path(tempfile.mkdtemp()), speech.CACHE_DIR
        speech.CACHE_DIR = self.dir / "common_lines"
        self.sp = speech.Speech.__new__(speech.Speech)
        self.sp._cache, self.made = {}, []
        self.sp.synth = lambda text, *a, **k: (self.made.append(text), (np.zeros(8, dtype=np.float32), 24000))[1]

    def tearDown(self):
        speech.CACHE_DIR = self.real
        shutil.rmtree(self.dir, ignore_errors=True)

    def files(self):
        return list(self.dir.rglob("*.wav"))

    def test_only_lines_to_keep_reach_the_disk(self):
        self.sp.line("bobby says hi", "af_bella", 1.0, 0, 0)
        self.assertEqual(self.files(), [])
        self.sp.line("Done.", "af_bella", 1.0, 0, 0, keep=True)
        self.assertEqual(len(self.files()), 1)

    def test_a_private_line_isnt_even_kept_in_memory(self):
        self.sp.line("bobby says hi", "af_bella", 1.0, 0, 0, private=True)
        self.assertEqual((self.sp._cache, self.files()), ({}, []))
        self.sp.line("It's 4 degrees.", "af_bella", 1.0, 0, 0)  # an ordinary one is, so repeats are instant
        self.sp.line("It's 4 degrees.", "af_bella", 1.0, 0, 0)
        self.assertEqual(self.made, ["bobby says hi", "It's 4 degrees."])

    def test_private_words_arent_learned(self):
        lexicon = self.dir / "lexicon.txt"
        lexicon.write_text("bruno b\nsurgery s\n", encoding="utf-8")
        w = speech.Words([lexicon], self.dir / "learned.txt")
        w.speakable("the surgeries of brunos", learn=False)
        self.assertEqual((w.new, w.pending), ({}, {}))
        w.speakable("the surgeries")
        self.assertTrue(w.new)

    def test_sound_files_from_before_are_deleted(self):
        old = self.dir / "voice_lines"
        old.mkdir()
        (old / "a.wav").write_bytes(b"x")
        speech.remove_old_lines(self.dir)
        self.assertFalse(old.exists())
        speech.remove_old_lines(self.dir)  # nothing there: fine


class OldEngines(unittest.TestCase):
    def test_only_mirages_own_old_files_are_removed(self):
        d = Path(tempfile.mkdtemp())
        real = (speech.HOME, speech.BASE_DIR, speech.subprocess.run, speech.Path.home)
        shared = d / "home" / ".cache" / "huggingface" / "hub" / "models--Systran--faster-whisper-small"
        shared.mkdir(parents=True)
        (d / "data" / "voice_model").mkdir(parents=True)

        def no(*a, **k):
            raise AssertionError("it ran a program")
        try:
            speech.HOME, speech.BASE_DIR, speech.subprocess.run = d / "data", d / "app", no
            speech.Path.home = classmethod(lambda cls: d / "home")
            speech.remove_old_engines()
            self.assertTrue(shared.exists())  # other programs use these
            self.assertFalse((d / "data" / "voice_model").exists())
        finally:
            speech.HOME, speech.BASE_DIR, speech.subprocess.run = real[:3]
            speech.Path.home = real[3]
            shutil.rmtree(d, ignore_errors=True)


class TheHelpReport(unittest.TestCase):
    def test_reminders_and_learned_words_are_left_out(self):
        for line in ("[10:00:00] Alarm: Reminder: call grandma about the surgery",
                     "[10:00:00] Alarm: Your surgery timer is done.", "[10:00:00] Voice learned: surgeries"):
            self.assertNotIn("surger", diagnostics.clean_line(line, ""), line)


class Clicks(unittest.TestCase):
    def setUp(self):
        self.asked, self.clicked, self.answer = [], [], False
        self.h = pc.Hands(log=lambda *a: None, confirm=lambda q: self.asked.append(q) or self.answer)
        self.h._check = self.h._settle = lambda: None
        self.h._watch = lambda: None
        self.h._ask = self.h.confirm  # (the real one also puts your window back in front)
        self.h.shot = ((0, 0, 1000, 1000), None, 1)
        self.under, self.win = ("", ""), NS(exe="somegame", title="Some Game", app="Some Game", hwnd=7, pid=70)
        self.focused, self.box = [], (0, 0, 500, 500)
        self.real = {n: getattr(pc, n) for n in ("thing_at", "click_at", "window_at", "cursor", "focus", "place_of")}
        pc.focus = lambda w: self.focused.append(w.hwnd) or True
        pc.place_of = lambda w: self.box
        pc.thing_at = lambda x, y: self.under
        pc.window_at = lambda x, y: self.win
        pc.click_at = lambda *a, **k: self.clicked.append(a)
        pc.cursor = lambda: (0, 0)

    def tearDown(self):
        for n, f in self.real.items():
            setattr(pc, n, f)

    def click(self, target="500,500"):
        out = self.h.click(target)
        return out

    def test_something_without_a_name_is_asked_about_once_per_window(self):
        self.assertIn("said no", self.click())
        self.assertEqual((len(self.asked), self.clicked), (1, []))
        self.answer = True
        self.click(), self.click()
        self.assertEqual((len(self.asked), len(self.clicked)), (2, 2))
        self.win = NS(exe="other", title="Other", app="Other", hwnd=8, pid=80)
        self.click()
        self.assertEqual(len(self.asked), 3)
        self.h.end()  # the next task starts from nothing
        self.click()
        self.assertEqual(len(self.asked), 4)

    def test_chats_and_shops_are_asked_about_every_time(self):
        self.answer = True
        for exe, title in (("discord", "@bob - Discord"), ("brave", "Checkout - Brave"), ("chrome", "Your cart")):
            self.win, self.asked[:] = NS(exe=exe, title=title, app=exe, hwnd=9, pid=90), []
            self.click(), self.click()
            self.assertEqual(len(self.asked), 2, title)

    def test_the_name_of_the_whole_window_is_no_name(self):
        self.win = NS(exe="somegame", title="#general | My Server - Discord", app="Discord", hwnd=7, pid=70)
        for kind in ("", "document", "group", "window"):
            self.under, self.asked[:] = ("#general | My Server", kind), []
            self.click()
            self.assertEqual(len(self.asked), 1, kind)

    def test_a_readable_button_is_just_clicked(self):
        self.under = ("Show details", "group")  # how a web page often calls its buttons
        self.click()
        self.assertEqual(self.asked, [])
        self.clicked.clear()
        self.under = ("Next page", "button")
        self.click()
        self.assertEqual((self.asked, len(self.clicked)), ([], 1))
        self.under = ("Send", "text")
        self.click()
        self.assertEqual((self.asked, len(self.clicked)), (["Should I click Send?"], 1))

    def listed(self):
        self.h.items = [pc.Control(1, "Save", "button", (0, 0, 10, 10))]
        self.h.remember_place(self.win)

    def test_a_listed_control_is_clicked_where_it_was(self):
        self.listed()
        self.click("1")
        self.assertEqual(len(self.clicked), 1)
        self.win = NS(exe="somegame", title="a menu", app="Some Game", hwnd=99, pid=70)  # its own menu on top is fine
        self.click("1")
        self.assertEqual(len(self.clicked), 2)

    def test_a_window_that_moved_isnt_clicked(self):
        self.listed()
        self.box = (40, 0, 540, 500)
        with self.assertRaisesRegex(ValueError, "moved"):
            self.click("1")
        self.assertEqual(self.clicked, [])

    def test_another_window_on_top_is_moved_out_of_the_way_or_left(self):
        self.listed()
        mine, other = self.win, NS(exe="mirage", title="Mirage", app="Mirage", hwnd=5, pid=1)
        self.win = other
        pc.focus = lambda w: setattr(self, "win", mine) or True  # Mirage's window goes behind it again
        self.click("1")
        self.assertEqual(len(self.clicked), 1)
        self.win = other
        pc.focus = lambda w: False
        with self.assertRaisesRegex(ValueError, "in the way"):
            self.click("1")
        self.assertEqual(len(self.clicked), 1)

    def test_a_listed_control_without_a_name(self):
        self.h.items = [pc.Control(1, "", "text box", (0, 0, 10, 10)), pc.Control(2, "Search", "text box", (0, 0, 10, 10))]
        self.click("2")
        self.assertEqual(self.asked, [])
        self.click("1")  # a text box: clicking into one does nothing yet
        self.assertEqual((self.asked, len(self.clicked)), ([], 2))


if __name__ == "__main__":
    unittest.main()
