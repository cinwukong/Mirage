"""The engine's safety nets: what counts as yes, a "no" to a skill, forgetting, private words and a damaged settings
file. Only pretend parts and throwaway folders; nothing is written to your own log or settings."""
import collections
import json
import queue
import re
import shutil
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace as NS

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import listening  # noqa: E402
import memories  # noqa: E402
import mirage  # noqa: E402
import settings  # noqa: E402
import skills  # noqa: E402

_real = {}


def setUpModule():
    for name in ("LOG_PATH", "CONFIG_PATH"):
        _real[name] = getattr(settings, name)
    _real["folder"] = Path(tempfile.mkdtemp())
    settings.LOG_PATH = _real["folder"] / "mirage.log"


def tearDownModule():
    shutil.rmtree(_real.pop("folder"), ignore_errors=True)
    for name, value in _real.items():
        setattr(settings, name, value)


class YesOrNo(unittest.TestCase):
    def yes(self, text):
        return mirage.Engine._is_yes(mirage.Engine, text)

    def test_only_a_clear_yes_counts(self):
        for said in ("yes", "Yeah.", "yep, go ahead", "Mirage, yes please", "okay do it", "sure", "send it", "go for it",
                     "yes send it", "of course", "that's right", "yes yes", "ok, thanks"):
            self.assertTrue(self.yes(said), said)
        for said in ("ok hold on", "sure never mind", "right click it", "okay actually nah", "please leave it", "right",
                     "yes but not that one", "no", "wait", "yes or no", "what", "yesterday", "", "okay what is that",
                     "sure about that?", "don't send it", "please"):
            self.assertFalse(self.yes(said), said)


class AnsweringASkill(unittest.TestCase):
    def take(self, said, waiting=True):
        self.got, self.ended = [], []
        mirage.Engine._take(NS(
            hands=NS(active=False), _last_reply="Send “hi” to bobby on Discord?", _answer=lambda c: False,
            _follow_lock=threading.Lock(), _follow_pending=False, awaiting_until=0, cmd_q=NS(put=self.got.append),
            end_follow_up=lambda: self.ended.append(1), open_follow_up=lambda *a: None,
            voice=NS(say=lambda *a: None, speaking=threading.Event()), busy=False, _stops=lambda c: False,
            skillset=NS(waiting=lambda: waiting)), said, True)
        return [str(g) for g in self.got]

    def test_every_answer_reaches_the_skill_that_asked(self):
        for said in ("No.", "nope", "stop", "never mind", "hold on", "thanks", "yes", "okay"):
            self.assertEqual(self.take(said), [said], said)

    def test_an_answer_that_ends_things_doesnt_keep_the_microphone_open(self):
        self.take("No.")
        self.assertNotIsInstance(self.got[0], mirage.Heard)
        self.take("yes")
        self.assertIsInstance(self.got[0], mirage.Heard)

    def test_with_nothing_asked_no_still_ends_the_conversation(self):
        self.assertEqual(self.take("No.", waiting=False), [])
        self.assertTrue(self.ended)


class Forgetting(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.mem = memories.Memories(self.dir / "m.db")
        self.asked, self.answer = [], False
        self.engine = NS(memory=self.mem, skills=skills, confirm=lambda q: self.asked.append(q) or self.answer,
                         unlearn=lambda facts: None)

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def forget(self, words):
        return mirage.Engine.forget(self.engine, words)

    def test_one_memory_goes_without_asking(self):
        for f in ("The user's cat is called Bruno", "The user moved to a new location in May", "The user studies education"):
            self.mem.remember(f)
        self.assertEqual(self.forget("my cat"), "Forgotten.")
        self.assertEqual((len(self.mem.facts()), self.asked), (2, []))

    def test_several_are_asked_about_first(self):
        self.mem.remember("The user's cat is called Bruno")
        self.mem.remember("The user's cat is scared of thunder")
        self.assertEqual(self.forget("my cat"), "Okay, I kept them.")
        self.assertEqual(len(self.mem.facts()), 2)
        self.assertIn("2 things", self.asked[0])
        self.assertIn("Bruno", self.asked[0])
        self.answer = True
        self.assertEqual(self.forget("my cat"), "Forgotten.")
        self.assertEqual(self.mem.facts(), [])

    def test_nothing_like_that(self):
        self.mem.remember("The user studies education")
        self.assertEqual(self.forget("my cat"), "I couldn't find that in my memory.")
        self.assertEqual(self.forget("it"), "I couldn't find that in my memory.")


class ForgottenStaysForgotten(unittest.TestCase):
    def test_the_learner_doesnt_read_it_back_from_the_chat(self):
        import recall
        d = Path(tempfile.mkdtemp())
        try:
            chats, mem = recall.ChatLog(d / "c.db"), memories.Memories(d / "m.db")
            mem.remember("My sister Emma likes Earl Grey")
            chats.add("Remember that my sister Emma likes Earl Grey", "Got it. I'll remember that.")
            chats.add("Remember that Emma lives in Göteborg", "Got it. I'll remember that.")
            e = NS(memory=mem, skills=skills, chats=chats, confirm=lambda q: True)
            e.unlearn = lambda facts: mirage.Engine.unlearn(e, facts)
            self.assertEqual(mirage.Engine.forget(e, "Earl Grey"), "Forgotten.")
            self.assertEqual([r["you"] for r in chats.pending()], ["Remember that Emma lives in Göteborg"])
            e.chats = None  # no chat history: nothing to do
            mirage.Engine.unlearn(e, [{"text": "x"}])
        finally:
            del chats
            shutil.rmtree(d, ignore_errors=True)


class Answers(unittest.TestCase):
    def test_your_answer_to_a_question_is_shown(self):
        shown, ev, answer = [], threading.Event(), {}
        e = NS(_confirming=(ev, answer), emit=lambda kind, data: shown.append((kind, data)))
        self.assertTrue(mirage.Engine._answer(e, "Yes please"))
        self.assertEqual((shown, answer), ([("heard", "Yes please")], {"said": "Yes please"}))

    def test_a_reply_belongs_to_the_command_being_handled(self):
        v = PrivateWords.voice(self)
        v.say("Your pasta timer is done.")  # rang on its own, while a command was being handled
        self.assertIsNone(v.engine._last_reply)
        t = threading.Thread(target=lambda: v.say("It's 15:50."), name="mirage-worker")
        t.start(), t.join()
        self.assertEqual(v.engine._last_reply, "It's 15:50.")


class DeadMicrophone(unittest.TestCase):
    def test_a_microphone_that_stops_sending_sound_is_noticed(self):
        """Unplugged, it sends nothing at all; a quiet room still sends silence."""
        real, listening.MIC_SILENCE = listening.MIC_SILENCE, 0.2
        try:
            with self.assertRaisesRegex(RuntimeError, "stopped sending sound"):
                mirage.Engine._listen(NS(running=True, _restart_audio=threading.Event(), cfg={}, mic_muted=False), None,
                                      queue.Queue())
        finally:
            listening.MIC_SILENCE = real


class Capitals(unittest.TestCase):
    def test_the_words_as_you_said_them(self):
        m = re.match(r"^remember that (.+)$", "remember that my sister emma likes åre")
        self.assertEqual(mirage.as_said("Remember that my sister Emma likes Åre", m), "my sister Emma likes Åre")
        self.assertEqual(mirage.as_said("something else", m), "my sister emma likes åre")  # can't be lined up

    def test_hearing_keeps_capitals(self):
        import speech
        self.assertEqual(speech.strip_wake("Mirage, remember that Emma likes Åre."), (True, "remember that Emma likes Åre"))
        self.assertEqual(speech.strip_wake("Open Discord at 5 P.M."), (False, "Open Discord at 5 pm"))


class OldHearing(unittest.TestCase):
    """The basic recognizer, used until Mirage's own ears are installed."""
    def setUp(self):
        import download
        import zipfile
        self.dir, self.download = Path(tempfile.mkdtemp()), download
        self.zip = self.dir / "server.zip"
        with zipfile.ZipFile(self.zip, "w") as z:
            z.writestr("vosk-model/am/final.mdl", "x")
        self.real = (listening.MODEL_DIR, listening.DATA_DIR, download.fetch)
        listening.DATA_DIR, listening.MODEL_DIR = self.dir / "data", self.dir / "data" / "model"
        self.asked = []

        def fetch(url, dest, progress=None, label="", size=None, sha256=None):
            self.asked.append((url, size, sha256))
            Path(dest).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(self.zip, dest)
        download.fetch = fetch
        import urllib.request
        self.real_get, urllib.request.urlretrieve = urllib.request.urlretrieve, None  # never the real network

    def tearDown(self):
        import urllib.request
        urllib.request.urlretrieve = self.real_get
        listening.MODEL_DIR, listening.DATA_DIR, self.download.fetch = self.real
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_its_checked_and_unpacked_in_the_data_folder(self):
        listening.ensure_model()
        self.assertTrue((listening.MODEL_DIR / "am" / "final.mdl").exists())
        self.assertEqual(self.asked, [(listening.MODEL_URL, 41205931, "30f26242c4eb449f948e42cb302dd7a686cb29a3423a8367f99ff41780942498")])
        self.assertEqual([p.name for p in listening.DATA_DIR.iterdir()], ["model"])  # nothing left over
        listening.ensure_model()
        self.assertEqual(len(self.asked), 1)

    def test_leftovers_from_a_failed_try_dont_matter(self):
        (listening.DATA_DIR / "model.new" / "junk").mkdir(parents=True)
        listening.MODEL_DIR.mkdir()
        listening.ensure_model()
        self.assertTrue((listening.MODEL_DIR / "am" / "final.mdl").exists())


class PrivateWords(unittest.TestCase):
    def voice(self):
        v = mirage.Voice.__new__(mirage.Voice)
        v.engine = NS(_last_reply=None, emit=lambda *a: None, cfg={}, _cmd_n=0, COMMON_LINES=mirage.Engine.COMMON_LINES)
        v.q, v.speaking, v._hushed, v.current = queue.Queue(), threading.Event(), -1, ""
        v.said = collections.deque(maxlen=8)
        return v

    def test_only_mirages_own_common_lines_are_kept_as_sound(self):
        v = self.voice()
        v.say("Your dentist appointment is at nine.")
        v.say("Done.")
        v.say("Done.", private=True)
        self.assertEqual([v.keeps(v.q.get()) for _ in range(3)], [False, True, False])

    def test_private_words_stay_out_of_the_log(self):
        v = self.voice()
        settings.LOG_PATH.unlink(missing_ok=True)
        v.say("bobby says the code word is walrus", private=True)
        v.said.append((v.q.get(), time.time()))
        self.assertEqual(v.quote("the code word is walrus"), "(private)")  # the microphone heard it back
        self.assertNotIn("walrus", settings.LOG_PATH.read_text(encoding="utf-8"))
        v.said.clear()
        self.assertEqual(v.quote("open discord"), "'open discord'")


class SettingsFile(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        settings.CONFIG_PATH = self.dir / "config.json"
        settings.config_problem = ""

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def write(self, text):
        settings.CONFIG_PATH.write_text(text, encoding="utf-8")

    def test_a_damaged_file_falls_back_to_the_last_good_settings(self):
        self.write(json.dumps({"personality": "dry", "voice_commands": [{"phrase": "x"}]}))
        settings.load_config()  # a good start keeps a copy
        for broken in ('{"personality": "dry", ', "", "[]", "null", "\x00\x00\x00"):
            self.write(broken)
            cfg = settings.load_config()
            self.assertEqual((cfg["personality"], cfg["voice_commands"]), ("dry", [{"phrase": "x"}]), repr(broken))
            self.assertIn("last good", settings.config_problem)
            self.assertEqual(json.loads(settings.CONFIG_PATH.read_text(encoding="utf-8"))["personality"], "dry")

    def test_the_damaged_file_is_kept(self):
        self.write('{"anthropic_api_key": "sk-mine", ')
        cfg = settings.load_config()
        self.assertEqual(cfg["anthropic_api_key"], "")
        settings.save_config(cfg)
        kept = [p.read_text(encoding="utf-8") for p in self.dir.glob("config.damaged-*.json")]
        self.assertEqual(kept, ['{"anthropic_api_key": "sk-mine", '])
        self.assertIn("damaged", settings.config_problem)

    def test_a_file_that_cant_be_read_right_now_isnt_called_damaged(self):
        self.write(json.dumps({"personality": "dry"}))
        settings.load_config()
        real, tries = settings.read_settings, []

        def busy(path):
            tries.append(path)
            if path == settings.CONFIG_PATH and len(tries) < 3:
                raise PermissionError("in use")
            return real(path)
        settings.read_settings = busy
        try:
            self.assertEqual(settings.load_config()["personality"], "dry")
        finally:
            settings.read_settings = real
        self.assertEqual((list(self.dir.glob("config.damaged-*.json")), settings.config_problem), ([], ""))

    def test_a_file_that_stays_busy_is_never_lost(self):
        mine = json.dumps({"personality": "mine"})
        self.write(mine)
        real, settings.READ_TRIES = settings.read_settings, 2

        def busy(path):
            raise PermissionError("in use")
        settings.read_settings = busy
        try:
            cfg = settings.load_config()
        finally:
            settings.read_settings, settings.READ_TRIES = real, 25
        self.assertEqual(settings.config_problem, "")
        self.assertEqual(settings.CONFIG_PATH.read_text(encoding="utf-8"), mine)  # loading changed nothing
        settings.save_config(cfg)  # and before anything is saved over it, it's put aside
        self.assertEqual([p.read_text(encoding="utf-8") for p in self.dir.glob("config.damaged-*.json")], [mine])
        settings.save_config(cfg)
        self.assertEqual(len(list(self.dir.glob("config.damaged-*.json"))), 1)  # once

    def test_a_folder_that_cant_be_written_doesnt_stop_mirage(self):
        self.write("{broken")
        real = settings.save_config

        def full(cfg):
            raise OSError("disk full")
        settings.save_config = full
        try:
            self.assertTrue(settings.load_config()["wake_words"])
        finally:
            settings.save_config = real

    def test_settings_saved_from_several_places_at_once(self):
        cfg, wrong = {"n": 0}, []

        def save():
            for i in range(40):
                cfg[f"k{i}{threading.get_ident()}"] = i  # others change it meanwhile
                try:
                    settings.save_config(cfg)
                except Exception as e:
                    wrong.append(repr(e))
        threads = [threading.Thread(target=save) for _ in range(4)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        self.assertEqual(wrong, [])
        self.assertEqual(json.loads(settings.CONFIG_PATH.read_text(encoding="utf-8")), cfg)
        self.assertEqual(list(self.dir.glob("*.tmp")), [])

    def test_a_new_install_and_a_healthy_file(self):
        self.assertFalse(settings.load_config()["setup_done"])
        self.assertEqual(settings.config_problem, "")
        self.write(json.dumps({"apps": "nonsense"}))
        self.assertIsInstance(settings.load_config()["apps"], dict)


if __name__ == "__main__":
    unittest.main()
