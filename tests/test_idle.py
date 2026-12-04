"""Mirage idle in the tray: nothing wakes the processor many times a second (hologram.py, ui_web.py)."""
import sys
import time
import unittest
from collections import deque
from pathlib import Path
from types import SimpleNamespace as NS

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import hologram  # noqa: E402
import ui_web  # noqa: E402


class FakeHologram:
    """Stands in for the hologram's window: records what it's asked."""
    def __init__(self, root, get_cfg):
        self.root, self.got, self.level = root, [], 0.0

    def set_status(self, status):
        self.got.append(status)

    def timers_soon(self):
        """What the Tk thread has planned, looked at a moment from now (from a timer of its own)."""
        self.root.after(80, lambda: self.got.append(self.root.tk.call("after", "info")))

    def end(self):
        self.root.destroy()


def wait_for(test, secs=2.0):
    end = time.time() + secs
    while time.time() < end:
        if test():
            return True
        time.sleep(0.005)
    return False


class TheHologramThread(unittest.TestCase):
    def setUp(self):
        self.real = hologram.Hologram
        hologram.Hologram = FakeHologram
        self.t = hologram.HologramThread(lambda: {})
        self.assertTrue(self.t.ready.wait(5))

    @property
    def holo(self):
        return self.t.holo

    def tearDown(self):
        self.t.call("end")
        self.assertTrue(wait_for(lambda: self.t.holo is None))  # (Tk is let go of in its own thread)
        hologram.Hologram = self.real

    def test_a_call_is_handled_at_once(self):
        time.sleep(0.2)
        start = time.time()
        self.t.call("set_status", "thinking")
        self.assertTrue(wait_for(lambda: self.holo.got == ["thinking"]))
        self.assertLess(time.time() - start, 0.1)

    def test_nothing_runs_while_its_idle(self):
        self.t.call("timers_soon")
        self.assertTrue(wait_for(lambda: len(self.holo.got) == 1))
        self.assertIn(self.holo.got[0], ("", ()))  # no timer of its own: it sleeps until it's called

    def test_the_microphone_level_doesnt_wake_it(self):
        self.t.set_level(0.7)
        self.assertEqual(self.holo.level, 0.7)
        self.assertTrue(self.t.q.empty())

    def test_after_it_ended(self):
        self.t.call("end")
        time.sleep(0.2)
        start = time.time()
        self.t.call("set_status", "listening")  # Mirage is quitting: no error, and no wait
        self.assertLess(time.time() - start, 0.5)


class FakeRoot:
    def __init__(self):
        self.planned = []

    def after(self, ms, fn):
        self.planned.append((ms, fn))


class Drawing(unittest.TestCase):
    """The hologram draws about 30 times a second while it's up, and not at all while it's hidden."""
    def make(self):
        h = hologram.Hologram.__new__(hologram.Hologram)
        h.root, h.visible, h.blocked, h.hide_at, h.appear_t, h.captions, h._ticking = FakeRoot(), False, False, None, 0.0, None, False
        h.win = NS(attributes=lambda *a: None, deiconify=lambda: None, lift=lambda: None, withdraw=lambda: None)
        h._place = h._make_click_through = lambda: None
        h._use_logo = lambda: True
        h._draw_logo = lambda t, k: None
        h.drawn = 0
        return h

    def test_hidden_it_doesnt_draw(self):
        h = self.make()
        h._tick()
        self.assertEqual(h.root.planned, [])

    def test_shown_it_draws_until_hidden(self):
        h = self.make()
        h._show()
        h._show()  # already up: still one timer
        self.assertEqual(len(h.root.planned), 1)
        h.root.planned.pop()[1]()
        self.assertEqual(len(h.root.planned), 1)
        h._hide_now()
        h.root.planned.pop()[1]()
        self.assertEqual(h.root.planned, [])
        h._show()  # and again
        self.assertEqual(len(h.root.planned), 1)


class TheWindow(unittest.TestCase):
    def app(self):
        a = ui_web.App.__new__(ui_web.App)
        a.events, a.level, a.messages, a.tray, a.engine = deque(), None, deque(), None, None
        a.levels = []
        a.holo = NS(call=lambda *x: None, set_level=a.levels.append)
        return a

    def test_the_level_goes_to_a_shown_window(self):
        a = self.app()
        a._hidden = False
        a.on_engine_event("level", 0.4)
        self.assertEqual(a.drain(), [["level", 0.4]])
        self.assertEqual(a.levels, [0.4])

    def test_but_not_to_a_hidden_one(self):
        a = self.app()
        a._hidden = True
        a.on_engine_event("level", 0.4)
        self.assertEqual(a.drain(), [])
        self.assertEqual(a.levels, [0.4])  # the hologram still gets it


class ThePage(unittest.TestCase):
    def test_it_asks_for_news_slowly_while_hidden(self):
        js = (Path(__file__).resolve().parents[1] / "web" / "app.js").read_text(encoding="utf-8")
        self.assertIn("document.hidden ? 1000 : 80", js)
        self.assertIn('addEventListener("visibilitychange"', js)


if __name__ == "__main__":
    unittest.main()
