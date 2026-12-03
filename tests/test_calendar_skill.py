"""The Calendar skill (skills/calendar/skill.py): timers that survive restarts, reminders (weekdays too) and the
to-do list, all kept inside Mirage."""
import importlib.util
import unittest
from datetime import datetime, timedelta, timezone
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
        self.told = 0  # times the Home page was told something changed

    def home_changed(self):
        self.told += 1

    def alarm(self, text):
        self.rang.append(text)

    def ask(self, question, on_answer):
        self.question = on_answer
        return question

    def log(self, msg):
        pass


class Base(unittest.TestCase):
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

    def goto(self, *when):
        self.t = datetime(*when)
        self.skill.tick()

    def home(self):
        return self.skill.home()["items"]


class CalendarTest(Base):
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
        self.assertEqual(self.say("set a timer for an hour and a half"), "Timer set for 1 hour and 30 minutes.")
        self.assertEqual(self.say("set a timer for two minutes and a half"), "Timer set for 2 minutes and 30 seconds.")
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


class Repeats(Base):
    def test_every_monday(self):
        self.assertEqual(self.say("remind me every monday at 8 to take out the bins"),
                         "Okay, I'll remind you every Monday at 08:00, starting on Monday 7 December.")
        self.goto(2026, 12, 7, 7, 59)
        self.assertEqual(self.m.rang, [])
        self.goto(2026, 12, 7, 8, 0)
        self.assertEqual(self.m.rang, ["Reminder: take out the bins"])
        self.goto(2026, 12, 14, 8, 0)
        self.goto(2026, 12, 14, 8, 1)
        self.assertEqual(len(self.m.rang), 2)
        self.assertEqual(self.say("what are my reminders"), "Your reminders: take out the bins every Monday at 08:00.")

    def test_the_ways_to_say_it(self):
        for said, how in (
                ("every monday at 8 remind me to take out the bins", "every Monday at 08:00, starting on Monday 7 December"),
                ("remind me to take out the bins every monday at 8", "every Monday at 08:00, starting on Monday 7 December"),
                ("remind me on mondays at 8 am to take out the bins", "every Monday at 08:00, starting on Monday 7 December"),
                ("please remind me each monday at 8 that the bins go out", "every Monday at 08:00, starting on Monday 7 December"),
                ("set a reminder every monday at 8 to take out the bins", "every Monday at 08:00, starting on Monday 7 December"),
                ("remind me every day at 9 pm to take my pills", "every day at 21:00, starting today"),
                ("remind me daily at 9 to take my pills", "every day at 09:00, starting tomorrow"),
                ("set a daily reminder to take my pills at 9", "every day at 09:00, starting tomorrow"),
                ("remind me every morning to take my pills", "every day at 09:00, starting tomorrow"),
                ("remind me every evening at 8 to take my pills", "every day at 20:00, starting today"),
                ("every night remind me to lock the door", "every day at 21:00, starting today"),
                ("every weekday at 7:30 remind me to get up", "every weekday at 07:30, starting tomorrow"),
                ("remind me on weekdays at 5 pm to stretch", "every weekday at 17:00, starting today"),
                ("remind me every weekend at 10 to clean", "every Saturday and Sunday at 10:00, starting on Saturday"),
                ("remind me every monday and thursday at 6 pm to train", "every Monday and Thursday at 18:00, starting today"),
                ("remind me every monday, wednesday and friday at 7 am to run", "every Monday, Wednesday and Friday at 07:00, starting on Wednesday"),
                ("remind me every friday afternoon to call mom", "every Friday at 14:00, starting on Friday"),
                ("remind me every friday at 3 to call mom", "every Friday at 15:00, starting on Friday"),
                ("remind me every 3 days at noon to water the plants", "every 3 days at 12:00, starting today"),
                ("remind me to water the plants every other day at 9", "every 2 days at 09:00, starting tomorrow"),
                ("remind me every two weeks on friday at 3 pm to send the invoice", "every 2 weeks on Friday at 15:00, starting on Friday"),
                ("remind me every other tuesday at 9 to send the invoice", "every 2 weeks on Tuesday at 09:00, starting tomorrow"),
                ("remind me every week on sunday at 6 pm to plan the week", "every Sunday at 18:00, starting on Sunday"),
                ("remind me weekly on sunday at 6 pm to plan the week", "every Sunday at 18:00, starting on Sunday"),
                ("remind me every week at 11 to plan the week", "every Monday at 11:00, starting today"),
                ("remind me every month on the 15th at 9 to pay rent", "every month on the 15th at 09:00, starting on Tuesday 15 December"),
                ("remind me on the first of every month to pay rent", "every month on the 1st at 09:00, starting tomorrow"),
                ("remind me on the last day of every month at noon to pay rent", "on the last day of every month at 12:00, starting today"),
                ("remind me monthly on the twenty second at 10 to pay rent", "every month on the 22nd at 10:00, starting on Tuesday 22 December"),
                ("remind me every day at 8 starting friday to stretch", "every day at 08:00, starting on Friday"),
        ):
            self.m.settings.clear()
            self.assertEqual(self.say(said), f"Okay, I'll remind you {how}.", said)
            text = self.m.settings["reminders"][0]["text"]
            for word in ("every", "each", "daily", "month", "day", "remind", " at ", "starting"):
                self.assertNotIn(word, text, said)
        self.m.settings.clear()
        self.say("every monday at 8 remind me to take out my bins")
        self.assertEqual(self.m.settings["reminders"][0]["text"], "take out your bins")

    def test_the_day_first_and_the_time_after(self):
        self.assertEqual(self.say("every day remind me at 8 pm to lock the door"), "Okay, I'll remind you every day at 20:00, starting today.")
        self.assertEqual(self.say("tomorrow remind me at 9 to call mom"), "Okay, I'll remind you tomorrow at 09:00.")

    def test_every_that_isnt_a_repeat(self):
        for said, how in (("remind me at 5 pm to call every client", "at 17:00"),
                          ("remind me friday at 3 to write the weekly report", "on Friday at 15:00"),
                          ("remind me tomorrow at 9 to read every day news", "tomorrow at 09:00"),
                          ("remind me on monday at 5 pm to pay rent", "at 17:00")):
            self.m.settings.clear()
            self.assertEqual(self.say(said), f"Okay, I'll remind you {how}.", said)
            self.assertNotIn("every", self.m.settings["reminders"][0])

    def test_what_it_cant_repeat(self):
        for said in ("remind me every hour to drink water", "remind me to check the oven every 10 minutes",
                     "remind me every year to renew the domain", "remind me on the first monday of every month to pay rent"):
            self.assertIn("I can repeat a reminder", self.say(said), said)
        self.assertEqual(self.m.settings.get("reminders") or [], [])

    def test_when_first_then_what_also_once(self):
        self.assertEqual(self.say("friday at 3 remind me to call mom"), "Okay, I'll remind you on Friday at 15:00.")
        self.assertEqual(self.say("in 20 minutes remind me to stretch"), "Okay, I'll remind you at 10:20.")
        self.assertIsNone(self.skill.claim("in the car remind me to buy milk"))

    def test_a_repeating_reminder_without_a_repeat_asks(self):
        self.assertEqual(self.say("set a repeating reminder to water the plants"), "How often, and at what time?")
        self.assertEqual(self.answer("every 3 days at noon"), "Okay, I'll remind you every 3 days at 12:00, starting today.")
        self.assertEqual(self.m.settings["reminders"][0]["text"], "water the plants")
        self.say("set a repeating reminder to water the plants")
        self.assertEqual(self.answer("no idea"), "I couldn't tell how often, so I didn't set it.")

    def test_days_and_months_go_on_right(self):
        self.say("remind me every 3 days at noon to water the plants")
        for d in (30, 33, 36):
            self.t = datetime(2026, 11, 30, 12) + timedelta(days=d - 30)
            self.skill.tick()
        self.assertEqual(len(self.m.rang), 3)
        self.later(days=1)
        self.assertEqual(len(self.m.rang), 3)
        self.m.settings.clear()
        self.goto(2027, 1, 20, 9)
        self.say("remind me on the last day of every month at 10 to pay rent")
        days = []
        for _ in range(4):
            days.append(self.m.settings["reminders"][0]["when"][:10])
            self.t = datetime.fromisoformat(self.m.settings["reminders"][0]["when"])
            self.skill.tick()
        self.assertEqual(days, ["2027-01-31", "2027-02-28", "2027-03-31", "2027-04-30"])
        self.m.settings.clear()
        self.goto(2027, 5, 3, 9)  # a Monday
        self.say("remind me every two weeks on friday at 3 pm to send the invoice")
        self.goto(2027, 5, 7, 15)
        self.assertEqual(self.m.settings["reminders"][0]["when"], "2027-05-21T15:00:00")

    def test_missed_ones_are_said_once(self):
        self.say("remind me every day at 8 to take my pills")
        self.goto(2026, 12, 1, 8, 0)
        self.assertEqual(self.m.rang, ["Reminder: take your pills"])
        self.t = datetime(2026, 12, 4, 10, 30)  # closed, or asleep, for three days
        self.skill = self.fresh()
        self.skill.tick()
        self.skill.tick()
        self.assertEqual(self.m.rang[1:], ["Reminder, missed at 08:00: take your pills"])
        self.assertEqual(self.m.settings["reminders"][0]["when"], "2026-12-05T08:00:00")

    def test_missed_once_ones_too(self):
        self.say("remind me at 5 pm to stretch")
        self.say("remind me in 20 minutes to eat")
        self.t = datetime(2026, 12, 1, 9, 0)
        self.skill = self.fresh()
        self.skill.tick()
        self.assertEqual(self.m.rang, ["Reminder, missed yesterday at 10:20: eat", "Reminder, missed yesterday at 17:00: stretch"])

    def test_a_broken_repeat_doesnt_hang(self):
        self.m.settings["reminders"] = [{"id": 1, "when": "2026-11-30T09:00:00", "text": "x", "every": {"unit": "week", "n": 1, "days": []}}]
        self.skill.tick()
        self.assertEqual(self.m.settings["reminders"][0]["when"], "2026-12-07T09:00:00")

    def test_survives_a_restart(self):
        self.say("remind me every monday at 8 to take out the bins")
        self.skill = self.fresh()
        self.goto(2026, 12, 7, 8, 0)
        self.assertEqual(self.m.rang, ["Reminder: take out the bins"])

    def test_cancelling_asks_this_time_or_all(self):
        self.say("remind me every monday at 8 to take out the bins")
        self.assertEqual(self.say("cancel the reminder to take out the bins"),
                         "Just the next time, on Monday 7 December at 08:00, or every time?")
        self.assertEqual(self.answer("just this time"), "Okay, not on Monday 7 December. The next one is on Monday 14 December at 08:00.")
        self.goto(2026, 12, 7, 8, 0)
        self.assertEqual(self.m.rang, [])
        for reply, want in (("hmm", "I didn't catch which, so I kept it."), ("no", "Okay, I kept it."), ("neither", "Okay, I kept it."),
                            ("don't cancel it", "Okay, I kept it."), ("not every time", "Okay, I kept it.")):
            self.say("cancel the reminder to take out the bins")
            self.assertEqual(self.answer(reply), want)
        self.assertEqual(len(self.m.settings["reminders"]), 1)
        for reply in ("no, just this time", "only this monday", "just the next"):
            self.say("cancel the reminder to take out the bins")
            self.assertIn("The next one is", self.answer(reply), reply)
        self.say("cancel the reminder to take out the bins")
        self.assertEqual(self.answer("all of them"), "Okay, I won't remind you to take out the bins any more.")
        self.assertEqual(self.say("what are my reminders"), "You have no reminders.")

    def test_cancelling_without_being_asked(self):
        def again():
            self.m.settings.clear()
            self.say("remind me every monday at 8 to take out the bins")
        again()
        self.assertEqual(self.say("stop reminding me to take out the bins"), "Okay, I won't remind you to take out the bins any more.")
        again()
        self.assertEqual(self.say("skip the reminder to take out the bins"),
                         "Okay, not on Monday 7 December. The next one is on Monday 14 December at 08:00.")
        again()
        self.assertIn("any more", self.say("cancel the reminder to take out the bins every time"))
        again()
        self.assertIn("The next one is", self.say("cancel the reminder to take out the bins this time"))
        again()
        self.assertIn("Just the next time", self.say("cancel the bins reminder"))
        again()
        self.assertIn("Just the next time", self.say("cancel my reminder"))
        self.assertIsNone(self.skill.claim("cancel the dentist reminder"))  # none of its own: the brain's
        self.assertIsNone(self.skill.claim("stop reminding me of my ex"))

    def test_the_page_shows_repeats(self):
        p = self.skill.action("add_reminder", {"text": "every Monday at 8 to take out the bins"})
        self.assertEqual([(i["title"], i["sub"]) for i in p["items"]], [("Take out the bins", "On Monday 7 December at 08:00, every Monday")])
        self.assertIn("I can repeat", self.skill.action("add_reminder", {"text": "every hour to drink water"}))
        p = self.skill.action("remove_reminder", {"key": p["items"][0]["key"]})
        self.assertEqual(p["items"], [])

    def test_the_brain_can_repeat(self):
        run = self.skill.run_tool
        self.assertEqual(run("set_reminder", {"when": "2026-12-07T08:00", "text": "take out the bins", "every": "every monday"}),
                         "Okay, I'll remind you every Monday at 08:00, starting on Monday 7 December.")
        self.assertEqual(run("set_reminder", {"when": "at 9 pm", "text": "pills", "every": "daily"}),
                         "Okay, I'll remind you every day at 21:00, starting today.")
        self.assertIn("I can repeat", run("set_reminder", {"when": "at 9 pm", "text": "pills", "every": "every hour"}))
        self.assertEqual(run("set_reminder", {"when": "at 9 pm", "text": "pills", "every": ""}), "Okay, I'll remind you at 21:00.")
        self.assertEqual(run("set_reminder", {"when": "every friday at 3", "text": "call mom"}),
                         "Okay, I'll remind you every Friday at 15:00, starting on Friday.")

    def test_an_explicit_morning_time(self):
        self.assertEqual(self.say("remind me friday at 03:00 to catch the bus"), "Okay, I'll remind you on Friday at 03:00.")
        self.assertEqual(self.say("remind me every friday at 05:00 to catch the bus"),
                         "Okay, I'll remind you every Friday at 05:00, starting on Friday.")


class Snooze(Base):
    def ring_bins(self):
        self.say("remind me every monday at 8 to take out the bins")
        self.goto(2026, 12, 7, 8, 0)

    def test_ten_minutes_if_you_dont_say(self):
        self.say("remind me at 5 pm to stretch")
        self.goto(2026, 11, 30, 17, 0)
        self.later(minutes=2)
        self.assertEqual(self.say("snooze"), "Okay, I'll remind you again in 10 minutes.")
        self.later(minutes=9, seconds=59)
        self.assertEqual(len(self.m.rang), 1)
        self.later(seconds=1)
        self.assertEqual(self.m.rang, ["Reminder: stretch", "Reminder: stretch"])
        self.assertEqual(self.say("snooze it for an hour and a half"), "Okay, I'll remind you again in 1 hour and 30 minutes.")

    def test_a_timer(self):
        self.say("set a pasta timer for 5 minutes")
        self.later(minutes=5)
        self.assertEqual(self.say("snooze 20 minutes"), "Okay, your pasta timer rings again in 20 minutes.")
        self.later(minutes=20)
        self.assertEqual(self.m.rang, ["Your pasta timer is done."] * 2)
        self.assertEqual(self.say("remind me again in 5 minutes"), "Okay, your pasta timer rings again in 5 minutes.")

    def test_remind_me_again_about_something_is_a_new_one(self):
        self.say("set a pasta timer for 5 minutes")
        self.later(minutes=5)
        self.assertEqual(self.say("remind me again tomorrow at 9 to call mom"), "Okay, I'll remind you tomorrow at 09:00.")
        self.assertEqual(self.say("remind me again in 5 minutes to call mom"), "Okay, I'll remind you at 10:10.")

    def test_a_snoozed_repeat_keeps_repeating(self):
        self.ring_bins()
        self.say("snooze")
        self.goto(2026, 12, 7, 8, 10)
        self.goto(2026, 12, 14, 8, 0)
        self.assertEqual(self.m.rang, ["Reminder: take out the bins"] * 3)

    def test_only_for_a_few_minutes(self):
        self.assertEqual(self.say("snooze"), "Nothing has rung in the last few minutes.")
        self.ring_bins()
        self.later(minutes=5)
        self.assertEqual(self.say("snooze"), "Nothing has rung in the last few minutes.")
        self.assertEqual(self.say("remind me again"), "Nothing has rung in the last few minutes.")

    def test_several_rang(self):
        for text in ("stretch", "call mom"):
            self.say(f"remind me at 5 pm to {text}")
        self.goto(2026, 11, 30, 17, 0)
        self.assertEqual(self.say("snooze the stretch reminder"), "Okay, I'll remind you again in 10 minutes.")
        self.assertEqual([r["text"] for r in self.m.settings["reminders"]], ["stretch"])
        self.say("remind me at 5:30 pm to eat")
        self.goto(2026, 11, 30, 17, 4)
        self.assertEqual(self.say("snooze everything"), "Okay, I'll remind you again in 10 minutes.")  # what's left: call mom
        self.later(minutes=10)
        self.assertEqual(self.m.rang[2:], ["Reminder: stretch", "Reminder: call mom"])
        self.assertEqual(self.say("snooze all for 30 minutes"), "Okay, 2 of them again in 30 minutes.")

    def test_until(self):
        self.say("remind me at 5 pm to stretch")
        self.goto(2026, 11, 30, 17, 0)
        self.assertEqual(self.say("snooze until 6"), "Okay, I'll remind you again at 18:00.")
        self.goto(2026, 11, 30, 18, 0)
        self.assertEqual(self.say("snooze until tomorrow"), "Okay, I'll remind you again tomorrow at 09:00.")
        self.goto(2026, 12, 1, 9, 0)
        self.assertEqual(self.say("snooze until the cows come home"), "I didn't catch how long. Say for example: snooze 20 minutes.")

    def test_cancelling_a_snoozed_repeat(self):
        self.ring_bins()
        self.say("snooze")
        self.say("cancel the reminder to take out the bins")
        self.assertEqual(self.answer("just this time"), "Okay, not this time. The next one is on Monday 14 December at 08:00.")
        self.goto(2026, 12, 7, 8, 10)
        self.assertEqual(len(self.m.rang), 1)
        self.goto(2026, 12, 14, 8, 0)
        self.say("snooze")
        self.say("stop reminding me to take out the bins")
        self.assertEqual(self.m.settings["reminders"], [])

    def test_rung_things_survive_a_reload(self):
        self.ring_bins()
        self.skill = self.fresh()
        self.assertEqual(self.say("snooze"), "Okay, I'll remind you again in 10 minutes.")


class Zone:
    """A clock in Stockholm: +1 in winter, +2 from 28 March to 31 October 2027."""
    SPRING, AUTUMN = 1806195600, 1824944400  # 2027-03-28 01:00 and 2027-10-31 01:00 in UTC

    def __init__(self, epoch):
        self.e = epoch

    def local(self, e):
        return datetime.fromtimestamp(e, timezone(timedelta(hours=2 if self.SPRING <= e < self.AUTUMN else 1))).replace(tzinfo=None)


class ClockChanges(Base):
    """L8: timers count real time; reminders keep the clock time you said."""
    def setUp(self):
        self.m = FakeMirage()

    def start(self, epoch):
        self.z = Zone(epoch)
        self.skill = calendar_skill.Skill(self.m, ticker=False, clock=lambda: self.z.e, local=self.z.local)

    def after(self, hours):
        self.z.e += hours * 3600
        self.skill.tick()

    def test_a_timer_in_spring(self):
        self.start(Zone.SPRING - 1800)  # 01:30, half an hour before
        self.assertEqual(self.z.local(self.z.e), datetime(2027, 3, 28, 1, 30))
        self.say("set a timer for 2 hours")
        self.assertIn("2 hours left", self.say("how much time is left"))
        self.after(1.9)
        self.assertEqual(self.m.rang, [])
        self.after(0.1)
        self.assertEqual(self.m.rang, ["Your timer is done."])

    def test_a_timer_in_autumn(self):
        self.start(Zone.AUTUMN - 1800)
        self.say("set a timer for 1 hour")
        self.say("remind me in 1 hour to stretch")
        self.after(0.9)
        self.assertEqual(self.m.rang, [])
        self.after(0.1)
        self.assertEqual(self.m.rang, ["Your timer is done.", "Reminder: stretch"])

    def test_a_reminder_keeps_its_clock_time(self):
        self.start(Zone.SPRING - 5 * 3600)  # the evening before
        self.say("remind me every day at 8 am to take my pills")
        self.say("remind me tomorrow at 7 am to get up")
        self.after(8.5)
        self.assertEqual(self.m.rang, [])
        self.after(0.5)
        self.assertEqual((self.z.local(self.z.e).hour, self.m.rang), (7, ["Reminder: get up"]))
        self.after(1)
        self.assertEqual(self.m.rang[1:], ["Reminder: take your pills"])
        self.after(24)
        self.assertEqual(len(self.m.rang), 3)

    def test_a_time_that_doesnt_exist(self):
        self.start(Zone.SPRING - 3600)
        self.say("remind me at 2:30 am to check the server")  # 02:00 to 03:00 is skipped
        self.after(1)
        self.assertEqual(len(self.m.rang), 1)
        self.assertIn("check the server", self.m.rang[0])

    def test_an_hour_that_comes_twice(self):
        self.start(Zone.AUTUMN - 7200)  # 01:00
        self.say("remind me every day at 2:30 am to check the server")
        for _ in range(8):
            self.after(0.5)
        self.assertEqual(len(self.m.rang), 1)
        self.assertIn("check the server", self.m.rang[0])

    def test_timers_from_before(self):
        self.start(Zone.SPRING + 3600)
        ends = datetime.fromtimestamp(self.z.e + 600).isoformat(timespec="seconds")  # (1.0.2 kept the PC's own clock time)
        self.m.settings["timers"] = [{"id": 1, "label": "pasta", "secs": 900, "ends": ends}]
        self.assertIn("10 minutes left", self.say("how much time is left"))
        self.assertEqual(self.home()[0]["ends"], self.z.e + 600)
        self.after(1 / 6)
        self.assertEqual(self.m.rang, ["Your pasta timer is done."])

    def test_older_mirage_can_still_read_them(self):
        self.start(Zone.SPRING + 3600)
        self.say("set a timer for 10 minutes")
        datetime.fromisoformat(self.m.settings["timers"][0]["ends"])


class Home(Base):
    def test_nothing_there_when_theres_nothing(self):
        self.assertEqual(self.skill.home(), {"items": []})
        self.say("add milk to my to-do list")
        self.assertEqual(self.skill.home(), {"items": []})

    def test_timers_and_the_next_reminder(self):
        self.say("remind me tomorrow at 3 pm to call mom")
        self.say("remind me at 5 pm to stretch")
        self.say("set a laundry timer for 45 minutes")
        self.say("set a timer for 10 minutes")
        timer, laundry, reminder = self.home()
        self.assertEqual(timer, {"key": "t4", "title": "Timer", "ends": self.t.timestamp() + 600, "secs": 600, "cancel": "home_cancel"})
        self.assertEqual((laundry["title"], laundry["secs"]), ("Laundry timer", 2700))
        self.assertEqual(reminder, {"key": "r2", "icon": "bell", "title": "Stretch", "sub": "Today 17:00", "cancel": "home_cancel"})
        self.say("cancel the reminder to stretch")
        self.assertEqual(self.home()[-1]["sub"], "Tomorrow 15:00")

    def test_at_most_three_timers(self):
        for n in (5, 1, 4, 2, 3):
            self.say(f"set a timer for {n} minutes")
        h = self.skill.home()
        self.assertEqual([i["secs"] for i in h["items"]], [60, 120, 180])
        self.assertEqual(h["more"], {"label": "2 more timers", "page": "reminders"})
        self.later(minutes=1)
        h = self.skill.home()
        self.assertEqual([i["title"] for i in h["items"]], ["Timer is done", "Timer", "Timer", "Timer"])
        self.assertEqual(h["more"]["label"], "1 more timer")

    def test_a_repeating_one_asks_which(self):
        self.say("remind me every monday at 8 to take out the bins")
        i = self.home()[0]
        self.assertEqual((i["icon"], i["sub"]), ("repeat", "Monday 7 December 08:00, every Monday"))
        self.assertEqual(i["ask"], {"title": "Cancel “Take out the bins”?", "choices": [
            {"action": "home_skip", "label": "Just this time"}, {"action": "home_cancel", "label": "Every time", "style": "danger"}]})
        self.assertNotIn("cancel", i)
        self.assertEqual(self.skill.action("home_skip", {"key": i["key"]}), "Okay, not on Monday 7 December. The next one is on Monday 14 December at 08:00.")
        self.assertEqual(self.home()[0]["sub"], "Monday 14 December 08:00, every Monday")
        self.skill.action("home_cancel", {"key": i["key"]})
        self.assertEqual(self.home(), [])

    def test_ringing(self):
        self.say("remind me every monday at 8 to take out the bins")
        self.goto(2026, 12, 7, 7, 55)
        self.say("set a pasta timer for 5 minutes")
        self.goto(2026, 12, 7, 8, 0)
        bins = [i for i in self.home() if i["title"] == "Take out the bins" and i.get("rang")][0]
        self.assertEqual((bins["sub"], bins["buttons"]), ("Every Monday", [
            {"action": "home_snooze", "label": "Snooze 10 min", "style": "primary"}, {"action": "home_done", "label": "Done"}]))
        pasta = [i for i in self.home() if i["title"] == "Pasta timer is done"][0]
        self.assertEqual(pasta["sub"], "Just now")
        self.assertEqual(self.skill.action("home_snooze", {"key": pasta["key"]}), "Okay, your pasta timer rings again in 10 minutes.")
        self.assertIsNone(self.skill.action("home_done", {"key": bins["key"]}))
        self.assertEqual([(i["title"], i.get("rang"), i.get("secs")) for i in self.home()],
                         [("Pasta timer", None, 600), ("Take out the bins", None, None)])

    def test_a_snoozed_reminder_counts_down(self):
        self.say("remind me at 5 pm to stretch")
        self.goto(2026, 11, 30, 17, 0)
        self.skill.action("home_snooze", {"key": self.home()[0]["key"]})
        i = self.home()[0]
        self.assertEqual((i["title"], i["sub"], i["secs"], i["ends"]), ("Stretch", "Snoozed", 600, self.t.timestamp() + 600))
        self.skill.action(i["cancel"], {"key": i["key"]})
        self.assertEqual(self.home(), [])

    def test_gone_after_five_minutes(self):
        self.say("set a timer for 1 minute")
        self.later(minutes=1)
        told = self.m.told
        self.later(minutes=4, seconds=59)
        self.assertEqual(len(self.home()), 1)
        self.assertEqual(self.m.told, told)  # the page isn't bothered meanwhile
        self.later(seconds=1)
        self.assertEqual(self.home(), [])
        self.assertGreater(self.m.told, told)

    def test_the_page_hears_when_something_changed(self):
        def told():
            n, self.m.told = self.m.told, 0
            return n > 0
        told()
        self.say("set a timer for 10 minutes")
        self.assertTrue(told())
        self.say("add milk to my to-do list")
        self.assertFalse(told())
        self.say("cancel the timer")
        self.assertTrue(told())
        self.say("remind me on friday at 3 to call mom")
        told()
        self.goto(2026, 12, 1, 0, 0)  # another day: "Friday" may become "Tomorrow"
        self.assertTrue(told())
        self.later(seconds=1)
        self.assertFalse(told())

    def test_a_key_thats_gone(self):
        for name in ("home_snooze", "home_done", "home_cancel", "home_skip"):
            for key in ("t99", "r99", "g99", "", "x", None):
                self.assertIn(self.skill.action(name, {"key": key}), (None, "That one's gone already."), (name, key))

    def test_on_an_older_mirage(self):
        del FakeMirage.home_changed
        try:
            self.say("set a timer for 1 minute")
            self.later(minutes=1)
            self.assertEqual(self.m.rang, ["Your timer is done."])
        finally:
            FakeMirage.home_changed = lambda m: setattr(m, "told", m.told + 1)


class Reviewed(Base):
    """What the 1.1.0 review found."""
    def every(self, text):
        self.m.settings.clear()
        self.say(text)
        r = self.m.settings["reminders"][0]
        return r["text"], r["when"][5:16], r["every"]

    def test_every_2nd(self):
        days, weeks = {"unit": "day", "n": 2}, {"unit": "week", "n": 2, "days": [0]}
        self.assertEqual(self.every("remind me every 2nd day to water the plants"), ("water the plants", "12-01T09:00", days))
        self.assertEqual(self.every("remind me every 2nd monday at 18:00 to pay"), ("pay", "11-30T18:00", weeks))
        self.assertEqual(self.every("remind me every 3rd week on monday to clean")[2], {"unit": "week", "n": 3, "days": [0]})
        self.assertEqual(self.every("remind me every 2nd to pay rent")[2], {"unit": "month", "n": 1, "day": 2})

    def test_everyday_as_one_word(self):
        self.assertEqual(self.every("remind me everyday at 8 am to stretch"), ("stretch", "12-01T08:00", {"unit": "day", "n": 1}))
        self.say("remind me at 5 pm to wear everyday clothes")
        self.assertEqual(self.m.settings["reminders"][0]["text"], "wear everyday clothes")

    def test_monday_to_friday(self):
        weekdays = {"unit": "week", "n": 1, "days": [0, 1, 2, 3, 4]}
        for text in ("remind me monday to friday at 8 to get up", "remind me every monday through friday at 8 to get up",
                     "remind me to get up monday to friday at 8", "remind me from monday until friday at 8 am to get up"):
            self.assertEqual(self.every(text), ("get up", "12-01T08:00", weekdays), text)

    def test_two_times_in_one(self):
        for text in ("remind me every day at 8 am and 8 pm to take pills", "remind me every day at 8 and 20 to take pills"):
            self.assertIn("one time", self.say(text))
        self.assertIn("repeat a reminder", self.say("remind me twice a day to drink"))
        self.assertIn("repeat a reminder", self.say("remind me 3 times a week to train"))
        self.assertFalse(self.m.settings.get("reminders"))
        self.say("remind me at 5 pm to feed the dog twice a day")
        self.assertEqual(self.m.settings["reminders"][0]["text"], "feed the dog twice a day")

    def test_again(self):
        self.say("remind me again in 20 minutes to call mom")
        self.say("remind me again at 5 pm to call dad")
        self.assertEqual([r["text"] for r in self.m.settings["reminders"]], ["call mom", "call dad"])

    def test_again_tomorrow(self):
        for words, when in (("tomorrow", "2026-12-01T09:00:00"), ("at 5 pm", "2026-11-30T17:00:00"), ("on friday", "2026-12-04T09:00:00")):
            self.say("remind me at 10:01 am to call mom")
            self.later(minutes=1)
            self.skill.tick()
            self.say("remind me again " + words)
            r = self.m.settings["reminders"]
            self.assertEqual([(x["text"], x["when"]) for x in r], [("call mom", when)], words)
            self.m.settings["reminders"] = []
            self.t = MONDAY_10

    def test_the_clock_is_set_back(self):
        self.say("set a timer for 5 seconds")
        self.later(seconds=6)
        self.skill.tick()
        self.later(days=-1)
        self.skill.tick()
        self.assertEqual(self.skill.home()["items"], [])


if __name__ == "__main__":
    unittest.main()
