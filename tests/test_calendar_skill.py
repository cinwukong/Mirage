"""The Calendar skill (skills/calendar/skill.py): timers that survive restarts, reminders (weekdays too) and the
to-do list, all kept inside Mirage."""
import importlib.util
import unittest
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("calendar_skill", ROOT / "skills" / "calendar" / "skill.py")
calendar_skill = importlib.util.module_from_spec(spec)
spec.loader.exec_module(calendar_skill)

MONDAY_10 = datetime(2026, 11, 30, 10, 0)  # a Monday


class Settings(dict):
    def set(self, key, value):
        self[key] = value


class FakeMirage:
    def __init__(self):
        self.settings = Settings()
        self.rang = []
        self.question = None

    def alarm(self, text):
        self.rang.append(text)

    def ask(self, question, on_answer):
        self.question = on_answer
        return question

    def log(self, msg):
        pass


class CalendarTest(unittest.TestCase):
    def setUp(self):
        self.m = FakeMirage()
        self.t = MONDAY_10
        self.skill = self.fresh()

    def fresh(self):
        return calendar_skill.Skill(self.m, now=lambda: self.t, ticker=False)

    def say(self, text):
        c = self.skill.claim(text)
        self.assertIsNotNone(c, text)
        return c[1]()

    def answer(self, text):
        on_answer, self.m.question = self.m.question, None
        return on_answer(text)

    def later(self, **kw):
        self.t += timedelta(**kw)
        self.skill.tick()

    # ---- timers ----
    def test_a_timer_rings_when_its_done(self):
        self.assertEqual(self.say("set a timer for 10 minutes"), "Timer set for 10 minutes.")
        self.later(minutes=9)
        self.assertEqual(self.m.rang, [])
        self.later(minutes=1)
        self.assertEqual(self.m.rang, ["Your timer is done."])
        self.later(minutes=1)
        self.assertEqual(len(self.m.rang), 1)  # once

    def test_timers_with_a_name(self):
        self.assertEqual(self.say("set a pasta timer for 5 minutes"), "Pasta timer set for 5 minutes.")
        self.say("set a timer for 2 minutes for the eggs")
        self.later(minutes=5)
        self.assertEqual(self.m.rang, ["Your eggs timer is done.", "Your pasta timer is done."])

    def test_remind_me_in_is_a_timer_unless_it_says_what(self):
        self.assertEqual(self.say("remind me in 5 minutes"), "Timer set for 5 minutes.")
        self.assertTrue(self.say("remind me in 20 minutes to stretch").startswith("Okay, I'll remind you"))

    def test_how_long_asked_when_not_said(self):
        self.assertEqual(self.say("set a timer"), "How long should the timer be?")
        self.assertEqual(self.answer("two and a half minutes"), "Timer set for 2 minutes and 30 seconds.")

    def test_time_left_and_cancelling(self):
        self.assertEqual(self.say("how long is left on my timer"), "You have no timers running.")
        self.say("set a pasta timer for 5 minutes")
        self.later(seconds=30)
        self.assertEqual(self.say("how much time is left"), "Your pasta timer has 4 minutes and 30 seconds left.")
        self.say("set an eggs timer for 8 minutes")
        self.assertEqual(self.say("what timers do i have"),
                         "Your pasta timer has 4 minutes and 30 seconds left. Your eggs timer has 8 minutes left.")
        self.assertEqual(self.say("cancel the timer"), "Which one: pasta or eggs?")
        self.assertEqual(self.answer("eggs"), "Cancelled the eggs timer.")
        self.assertEqual(self.say("cancel the timer"), "Cancelled the pasta timer.")
        self.say("set a timer for 1 minute")
        self.say("set a timer for 2 minutes")
        self.assertEqual(self.say("cancel all timers"), "Cancelled 2 timers.")
        self.later(minutes=5)
        self.assertEqual(self.m.rang, [])

    def test_timers_survive_a_restart(self):
        self.say("set a pasta timer for 5 minutes")
        self.say("set a timer for 30 minutes")
        self.t += timedelta(minutes=10)  # Mirage was closed meanwhile
        self.skill = self.fresh()
        self.skill.tick()
        self.assertEqual(self.m.rang, ["Your pasta timer ended while I was closed."])
        self.later(minutes=20)
        self.assertEqual(self.m.rang[-1], "Your timer is done.")

    def test_a_reload_doesnt_ring_twice(self):
        self.say("set a timer for 1 minute")
        old = self.skill
        old.stop()
        self.skill = self.fresh()
        self.t += timedelta(minutes=1)
        old.tick(), self.skill.tick()
        self.assertEqual(self.m.rang, ["Your timer is done."])

    def test_your_own_capitals_are_kept(self):
        self.m.said = lambda words: {"call mom": "call Mom", "buy ikea shelf": "buy IKEA shelf"}.get(words, words)
        self.say("remind me friday at 3 to call mom")
        self.assertIn("call Mom", self.say("what are my reminders"))
        self.assertEqual(self.say("add buy ikea shelf to my to-do list"), "Added buy IKEA shelf to your to-do list.")
        self.assertEqual(self.say("check off ikea shelf"), "Nice. Checked off buy IKEA shelf.")

    def test_long_missed_timers_are_dropped_quietly(self):
        self.say("set a timer for 5 minutes")
        self.t += timedelta(hours=3)
        self.skill = self.fresh()
        self.skill.tick()
        self.assertEqual(self.m.rang, [])
        self.assertEqual(self.say("how long is left on my timer"), "You have no timers running.")

    # ---- reminders ----
    def test_a_reminder_at_a_time(self):
        self.assertEqual(self.say("remind me at 5 pm to stretch"), "Okay, I'll remind you at 17:00.")
        self.later(hours=6, minutes=59)
        self.assertEqual(self.m.rang, [])
        self.later(minutes=1)
        self.assertEqual(self.m.rang, ["Reminder: stretch"])

    def test_reminders_on_a_weekday(self):
        self.assertEqual(self.say("remind me friday at 3 to call mom"), "Okay, I'll remind you on Friday at 15:00.")
        self.assertEqual(self.say("remind me on monday to pay rent"), "Okay, I'll remind you on Monday 7 December at 09:00.")
        self.assertEqual(self.say("remind me monday at 5 pm to go running"), "Okay, I'll remind you at 17:00.")  # today's still ahead
        self.assertEqual(self.say("remind me tomorrow at 9 to water my plants"), "Okay, I'll remind you tomorrow at 09:00.")
        self.assertEqual(self.say("what are my reminders"),
                         "Your reminders: go running at 17:00; water your plants tomorrow at 09:00; "
                         "call mom on Friday at 15:00; pay rent on Monday 7 December at 09:00.")

    def test_when_is_asked_when_not_said(self):
        self.assertEqual(self.say("remind me to call grandma"), "When should I remind you?")
        self.assertEqual(self.answer("at 6 pm"), "Okay, I'll remind you at 18:00.")
        self.later(hours=8)
        self.assertEqual(self.m.rang, ["Reminder: call grandma"])

    def test_cancelling_reminders(self):
        self.say("remind me at 5 pm to stretch")
        self.say("remind me friday at 3 to call mom")
        self.assertEqual(self.say("cancel the reminder to call mom"), "Cancelled the reminder to call mom.")
        self.assertEqual(self.say("cancel the reminder about skydiving"), "I couldn't find that reminder.")
        self.assertEqual(self.say("clear my reminders"), "Cleared 1 reminder.")
        self.assertEqual(self.say("do i have any reminders"), "You have no reminders.")

    # ---- the to-do list ----
    def test_the_to_do_list(self):
        self.assertEqual(self.say("what's on my to-do list"), "Your to-do list is empty.")
        self.assertEqual(self.say("add buy milk to my to-do list"), "Added buy milk to your to-do list.")
        self.say("put call the bank on my todo list")
        self.assertEqual(self.say("what's on my to-do list"), "You have 2 things to do: buy milk; call the bank.")
        self.assertEqual(self.say("check off milk"), "Nice. Checked off buy milk.")
        self.assertEqual(self.say("check off skydiving"), "I couldn't find that on your to-do list.")
        self.assertIsNone(self.skill.claim("i finished skydiving"))  # only claimed when it's on the list: else just chat
        self.say("add skydiving to my to-do list")
        self.assertEqual(self.say("i finished skydiving"), "Nice. Checked off skydiving.")
        self.assertEqual(self.say("remove call the bank from my to-do list"), "Removed call the bank.")
        self.say("add a to my to-do list")
        self.assertEqual(self.say("clear my to-do list"), "Cleared your to-do list.")

    def test_words_that_only_look_like_to_dos(self):
        self.say("add submit report to my to-do list")
        for said in ("i did it", "complete the sentence", "mark my words", "i did that"):
            self.assertIsNone(self.skill.claim(said), said)
        self.assertEqual(self.say("i've done the report"), "Nice. Checked off submit report.")

    def test_more_ways_to_say_timers_and_reminders(self):
        self.assertEqual(self.say("set a timer for half an hour"), "Timer set for 30 minutes.")
        self.assertEqual(self.say("set a timer for seventy five minutes"), "Timer set for 1 hour and 15 minutes.")
        self.assertEqual(self.say("remind me to set a timer for the pasta"), "When should I remind you?")
        self.assertEqual(self.answer("at 6 pm"), "Okay, I'll remind you at 18:00.")
        self.assertEqual(self.say("set a reminder for 5 pm to stretch"), "Okay, I'll remind you at 17:00.")
        self.assertEqual(self.say("cancel my reminder"), "Which one? Say for example: cancel the reminder to stretch.")
        self.say("clear my reminders")
        self.say("remind me at 8 pm to read")
        self.assertEqual(self.say("cancel my reminder"), "Cancelled the reminder to read.")

    # ---- what it leaves alone ----
    def test_not_its_business(self):
        for said in ("what time is it", "open discord", "play some music", "what's the weather", "remember that i like tea",
                     "set the volume to 50"):
            self.assertIsNone(self.skill.claim(said), said)

    # ---- moving in from before 3.7.0 ----
    def test_old_to_dos_and_reminders_move_in_once(self):
        self.m.settings.update(old_todos=["buy milk", "call the bank"],
                               old_reminders=[{"id": 1, "when": "2026-11-30T17:00:00", "text": "stretch"}])
        self.skill = self.fresh()
        self.assertEqual(self.say("what's on my to-do list"), "You have 2 things to do: buy milk; call the bank.")
        self.assertEqual(self.say("what are my reminders"), "Your reminders: stretch at 17:00.")
        self.assertEqual((self.m.settings["old_todos"], self.m.settings["old_reminders"]), ([], []))
        self.skill = self.fresh()
        self.assertEqual(self.say("what's on my to-do list"), "You have 2 things to do: buy milk; call the bank.")

    # ---- its pages on the Skills page ----
    def test_pages(self):
        self.say("remind me at 5 pm to stretch")
        self.say("set a pasta timer for 5 minutes")
        p = self.skill.page("reminders")
        self.assertEqual([(i["title"], i["sub"]) for i in p["items"]],
                         [("Pasta timer", "Ends at 10:05"), ("Stretch", "At 17:00")])
        p = self.skill.action("add_reminder", {"text": "Friday at 3 to see Dr Olsson"})
        self.assertIn("See Dr Olsson", [i["title"] for i in p["items"]])
        p = self.skill.action("add_reminder", {"text": "friday at 3 to call mom"})
        self.assertIn(("Call mom", "On Friday at 15:00"), [(i["title"], i["sub"]) for i in p["items"]])
        self.assertIn("Add a time", self.skill.action("add_reminder", {"text": "call mom"}))
        key = [i["key"] for i in p["items"] if i["title"] == "Pasta timer"][0]
        p = self.skill.action("remove_reminder", {"key": key})
        self.assertNotIn("Pasta timer", [i["title"] for i in p["items"]])
        p = self.skill.action("add_todo", {"text": "buy milk"})
        self.assertEqual([i["title"] for i in p["items"]], ["buy milk"])
        p = self.skill.action("remove_todo", {"key": p["items"][0]["key"]})
        self.assertEqual(p["items"], [])

    # ---- for the brain ----
    def test_the_brain_can_use_it(self):
        self.assertEqual([t[0] for t in self.skill.tools()],
                         ["set_timer", "cancel_timer", "set_reminder", "list_reminders", "add_todo", "list_todos", "complete_todo"])
        run = self.skill.run_tool
        self.assertEqual(run("set_timer", {"seconds": "90", "label": ""}), "Timer set for 1 minute and 30 seconds.")
        self.assertEqual(run("set_reminder", {"when": "2026-12-01T08:00", "text": "dentist"}), "Okay, I'll remind you tomorrow at 08:00.")
        self.assertEqual(run("set_reminder", {"when": "friday at 3", "text": "call mom"}), "Okay, I'll remind you on Friday at 15:00.")
        self.assertIn("couldn't tell when", run("set_reminder", {"when": "soonish", "text": "x"}))
        self.assertIn("dentist", run("list_reminders", {}))
        self.assertEqual(run("add_todo", {"item": "buy milk"}), "Added buy milk to your to-do list.")
        self.assertEqual(run("list_todos", {}), "buy milk")
        self.assertEqual(run("complete_todo", {"item": "milk"}), "Nice. Checked off buy milk.")
        self.assertEqual(run("cancel_timer", {"label": ""}), "Cancelled your timer.")


if __name__ == "__main__":
    unittest.main()
