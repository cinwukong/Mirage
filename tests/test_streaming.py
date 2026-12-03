"""Replies said while they're written (replies.py), and stopping Mirage while it thinks or talks."""
import collections
import json
import queue
import shutil
import socket
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace as NS

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import brains  # noqa: E402
import local_brain  # noqa: E402
import mirage  # noqa: E402
import recall  # noqa: E402
import replies  # noqa: E402
import settings  # noqa: E402
import speech  # noqa: E402
import voice  # noqa: E402

_real = {}


def setUpModule():
    _real["log"], _real["dir"] = settings.LOG_PATH, Path(tempfile.mkdtemp())
    settings.LOG_PATH = _real["dir"] / "log"


def tearDownModule():
    settings.LOG_PATH = _real["log"]
    shutil.rmtree(_real["dir"], ignore_errors=True)


def wait_for(test, seconds=3):
    end = time.time() + seconds
    while time.time() < end:
        if test():
            return True
        time.sleep(0.01)
    return False


class SentencesTest(unittest.TestCase):
    def pieces(self, text, step=3):
        s, out = replies.Sentences(), []
        for i in range(0, len(text), step):
            out += s.feed(text[i:i + step])
        return out + s.flush()

    def test_whole_sentences_whatever_way_they_arrive(self):
        text = "Once upon a time. There was a dragon! Was it big? Yes… very"
        for step in (1, 2, 5, 100):
            self.assertEqual(self.pieces(text, step), ["Once upon a time.", "There was a dragon!", "Was it big?", "Yes…", "very"], step)

    def test_said_as_soon_as_its_finished(self):
        s = replies.Sentences()
        self.assertEqual(s.feed("Hello there."), [])  # more may follow ("3.5")
        self.assertEqual(s.feed(" And"), ["Hello there."])
        self.assertEqual(s.feed(" more.\n"), ["And more."])

    def test_dots_that_arent_ends(self):
        self.assertEqual(self.pieces("It is 3.5 metres. Dr. Olsson said so, e.g. J. Smith too. Fine."),
                         ["It is 3.5 metres.", "Dr. Olsson said so, e.g. J. Smith too.", "Fine."])
        self.assertEqual(self.pieces('He said "Go." Then he left.'), ['He said "Go."', "Then he left."])

    def test_thoughts_and_code_arent_said(self):
        for step in (1, 4, 50):
            self.assertEqual(self.pieces("<think>Hmm. Let me see. </think>Yes. Use this: ```print('a. b')\nx``` Done.", step),
                             ["Yes.", "Use this:   Done."], step)
            self.assertEqual(self.pieces("<think>Never closed. Really.", step), [], step)
        self.assertEqual(self.pieces("It costs < 5 kronor. Ok."), ["It costs < 5 kronor.", "Ok."])

    def test_a_long_list_doesnt_wait_for_its_end(self):
        s = replies.Sentences()
        out = s.feed(", ".join(f"thing number {i}" for i in range(30)))
        self.assertTrue(out)
        self.assertLess(len(out[0]), 230)


class FakeVoice:
    def __init__(self):
        self.parts = []

    def say_part(self, text):
        self.parts.append(text)


class FakeEngine:
    """As much of the engine as a brain needs."""
    def __init__(self):
        self.voice, self.events, self._cancelled, self._cmd_n = FakeVoice(), [], False, 7
        self.hands = NS(stopped=lambda: False, end=lambda: None, active=False, stop_reason="")
        self.cfg = {}

    def cancelled(self):
        return self._cancelled

    def stopped(self):
        return self._cancelled

    def emit(self, kind, data=None):
        self.events.append((kind, data))

    def set_status(self, *a):
        pass

    def set_level(self, *a):
        pass


class ReplyTest(unittest.TestCase):
    def test_the_line_grows_and_each_sentence_is_said(self):
        e = FakeEngine()
        r = replies.Reply(e, lambda s: s.replace("**", ""))
        r.feed("**Hello** there. How")
        self.assertEqual(e.voice.parts, ["Hello there."])
        r.feed(" are you?")
        whole = r.finish("ignored")
        self.assertIsInstance(whole, replies.Spoken)
        self.assertEqual(whole, "Hello there. How are you?")
        self.assertEqual(e.events, [("reply_part", (7, "Hello there.")), ("reply_part", (7, "Hello there. How are you?"))])

    def test_nothing_written_is_said_as_usual(self):
        r = replies.Reply(FakeEngine(), lambda s: s)
        whole = r.finish("Done.")
        self.assertNotIsInstance(whole, replies.Spoken)
        self.assertEqual(whole, "Done.")

    def test_stopped_keeps_what_was_said(self):
        e = FakeEngine()
        r = replies.Reply(e, lambda s: s)
        r.feed("One. Two. ")
        e._cancelled = True
        r.feed("Three. ")
        self.assertEqual((e.voice.parts, r.finish("x")), (["One.", "Two."], "One. Two. …"))
        r = replies.Reply(e, lambda s: s)
        self.assertEqual(r.finish("My brain had a problem."), "")


class Server(BaseHTTPRequestHandler):
    """A pretend llama-server that streams what the test tells it to."""
    script, seen, gone = [], [], threading.Event()

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        Server.seen.append(body)
        self.send_response(200)
        self.end_headers()
        try:
            for item in Server.script.pop(0):
                if isinstance(item, (int, float)):
                    end = time.time() + item
                    while time.time() < end:  # writing on: a closed connection shows
                        self.wfile.write(b": \n")
                        self.wfile.flush()
                        time.sleep(0.02)
                else:
                    self.wfile.write(b"data: " + json.dumps({"choices": [{"delta": item}]}).encode() + b"\n\n")
                    self.wfile.flush()
            self.wfile.write(b"data: [DONE]\n\n")
        except OSError:
            Server.gone.set()

    def log_message(self, *a):
        pass


class LocalStreaming(unittest.TestCase):
    def setUp(self):
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Server)
        self.server.daemon_threads = True
        threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()
        Server.script, Server.seen, Server.gone = [], [], threading.Event()
        self.llm = local_brain.LocalLLM(log=lambda m: None)
        self.llm.port, self.llm.key, self.llm.token = self.server.server_address[1], "qwen3.5-9b", "t"

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()

    def test_text_comes_as_its_written_and_the_message_is_whole_at_the_end(self):
        Server.script = [[{"role": "assistant"}, {"content": "Hel"}, {"reasoning_content": "secret"}, {"content": "lo."}]]
        got = []
        msg = self.llm.chat([{"role": "user", "content": "hi"}], on_text=got.append)
        self.assertEqual((got, msg["content"], msg.get("tool_calls")), (["Hel", "lo."], "Hello.", None))
        self.assertTrue(Server.seen[0]["stream"])

    def test_tool_calls_are_put_together(self):
        Server.script = [[{"tool_calls": [{"index": 0, "id": "a", "function": {"name": "get_weather", "arguments": '{"ci'}}]},
                          {"tool_calls": [{"index": 0, "function": {"arguments": 'ty": "Paris"}'}}]},
                          {"tool_calls": [{"index": 1, "id": "b", "function": {"name": "set_timer", "arguments": "{}"}}]}]]
        msg = self.llm.chat([], tools=[{}], on_text=lambda t: None)
        self.assertEqual([(c["id"], c["function"]["name"], c["function"]["arguments"]) for c in msg["tool_calls"]],
                         [("a", "get_weather", '{"city": "Paris"}'), ("b", "set_timer", "{}")])

    def test_stopping_closes_the_request_at_once(self):
        for script in ([[5]], [[{"content": "Once upon"}, 5]]):  # before the first word, and in the middle
            Server.script, Server.gone = [list(x) for x in script], threading.Event()
            result = []
            t = threading.Thread(target=lambda: result.append(self.llm.chat([], on_text=lambda x: None)))
            t.start()
            self.assertTrue(wait_for(lambda: len(Server.seen) and not Server.script))
            time.sleep(0.1)
            began = time.time()
            self.llm.cancel()
            t.join(3)
            self.assertFalse(t.is_alive())
            self.assertLess(time.time() - began, 1)
            self.assertEqual(result[0].get("stopped"), True)
            self.assertTrue(Server.gone.wait(3))  # the server notices, so the graphics card stops too
            Server.seen.clear()
        self.llm.cancel()  # nothing going on: fine

    def test_a_connection_that_breaks_isnt_a_stop(self):
        class Breaks(Server):
            def do_POST(self):
                self.rfile.read(int(self.headers["Content-Length"]))
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b'data: {"choices": [{"delta": {"content": "Once"}}]}\n\n')
        self.server.RequestHandlerClass = Breaks
        with self.assertRaisesRegex(RuntimeError, "in the middle"):
            self.llm.chat([], on_text=lambda t: None)

    def test_a_refusal_says_why(self):
        self.server.RequestHandlerClass = type("No", (Server,), {"do_POST": lambda s: (
            s.rfile.read(int(s.headers["Content-Length"])), s.send_response(500), s.end_headers(), s.wfile.write(b"too long"))[0]})
        with self.assertRaisesRegex(RuntimeError, "500: too long"):
            self.llm.chat([], on_text=lambda t: None)

    def test_without_on_text_its_one_answer_as_before(self):
        class One(Server):
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                Server.seen.append(body)
                self.send_response(200)
                self.end_headers()
                self.wfile.write(json.dumps({"choices": [{"message": {"content": "Hi."}}]}).encode())
        self.server.RequestHandlerClass = One
        self.assertEqual(self.llm.chat([])["content"], "Hi.")
        self.assertFalse(Server.seen[0]["stream"])


class LocalBrainTest(unittest.TestCase):
    def brain(self, script):
        e = FakeEngine()
        b = brains.LocalBrain.__new__(brains.LocalBrain)
        b.e, b.lb, b.history, b.skills = e, local_brain, [], NS(run=lambda n, a: (e.events.append(("tool", n)), "Set.")[1])
        b.available, b._ensure_running, b._tools = lambda: True, lambda: (True, ""), lambda: []
        self.real = (brains.persona, brains.context_block)
        brains.persona, brains.context_block = lambda e: "p", lambda *a, **k: "c"
        self.addCleanup(lambda: setattr(brains, "persona", self.real[0]) or setattr(brains, "context_block", self.real[1]))

        def chat(messages, tools=None, think=False, on_text=None, **k):
            item = script.pop(0)
            if callable(item):
                return item(on_text)
            for t in item.get("text", []):
                if on_text:
                    on_text(t)
            return {"content": "".join(item.get("text", [])), "tool_calls": item.get("calls")}
        b.llm = NS(chat=chat, running=lambda: True, cancel=lambda: e.events.append(("cancel", None)), key=lambda: "qwen3.5-9b")
        b.key = lambda: "qwen3.5-9b"
        return e, b

    def test_a_reply_is_said_as_its_written(self):
        e, b = self.brain([{"text": ["Sure. ", "It's ", "Paris."]}])
        reply = b.ask("capital?", say=replies.Reply(e, brains._speakable))
        self.assertEqual((reply, e.voice.parts), ("Sure. It's Paris.", ["Sure.", "It's Paris."]))
        self.assertIsInstance(reply, replies.Spoken)
        self.assertEqual(b.history[-1]["content"], "Sure. It's Paris.")

    def test_around_a_tool(self):
        call = [{"id": "1", "function": {"name": "set_timer", "arguments": "{}"}}]
        e, b = self.brain([{"text": ["Let me do that"], "calls": call}, {"text": ["Your timer is set."]}])
        reply = b.ask("timer", say=replies.Reply(e, brains._speakable))
        self.assertEqual(e.voice.parts, ["Let me do that", "Your timer is set."])
        self.assertEqual(reply, "Let me do that Your timer is set.")
        self.assertIn(("tool", "set_timer"), e.events)

    def test_a_crash_before_the_first_sentence_starts_over_cleanly(self):
        def crash(on_text):
            on_text("The wea")
            raise RuntimeError("gone")
        e, b = self.brain([crash, {"text": ["The weather is fine."]}])
        up = [False, True]
        b.llm.running = lambda: up.pop(0) if up else True
        reply = b.ask("weather?", say=replies.Reply(e, brains._speakable))
        self.assertEqual((reply, e.voice.parts), ("The weather is fine.", ["The weather is fine."]))

    def test_taking_the_mouse_back_after_a_sentence(self):
        call = [{"id": "1", "function": {"name": "click", "arguments": "{}"}}]
        e, b = self.brain([{"text": ["I'll click it."], "calls": call}])
        e.hands.stop_reason = "you moved the mouse"

        def run(name, args):
            e.hands.stopped = lambda: True
            e.stopped = lambda: True
            return "STOPPED"
        b.skills.run = run
        reply = b.ask("click it", say=replies.Reply(e, brains._speakable))
        self.assertEqual(reply, "I'll click it. Okay, I stopped, you moved the mouse.")
        self.assertIsInstance(reply, replies.Spoken)  # one line, not two

    def test_without_say_nothing_is_said(self):
        e, b = self.brain([{"text": ["Discord"]}])
        self.assertEqual((b.ask("which?"), e.voice.parts), ("Discord", []))

    def test_stopping_starts_no_new_tool(self):
        call = [{"id": "1", "function": {"name": "set_timer", "arguments": "{}"}}]

        def stopped(on_text):
            on_text("Okay. I'll ")
            e._cancelled = True
            return {"content": "Okay. I'll ", "tool_calls": call, "stopped": True}
        e, b = self.brain([stopped, {"text": ["never"]}])
        reply = b.ask("timer", say=replies.Reply(e, brains._speakable))
        self.assertEqual((reply, e.voice.parts), ("Okay. …", ["Okay."]))
        self.assertNotIn(("tool", "set_timer"), e.events)
        self.assertIn("stopped", b.history[-1]["content"])  # it knows it was cut off


class ApiStreaming(unittest.TestCase):
    def test_the_api_brain(self):
        e = FakeEngine()
        b = brains.ApiBrain.__new__(brains.ApiBrain)
        b.e, b.skills, b.history, b._tools = e, NS(), [], lambda: []
        real = (brains.persona, brains.context_block)
        brains.persona, brains.context_block = lambda e: "p", lambda *a, **k: "c"
        closed = []

        class Stream:
            text_stream = ["Hello ", "there. ", "Bye."]

            def __enter__(self):
                return self

            def __exit__(self, *a):
                closed.append(1)

            def close(self):
                closed.append(1)

            def get_final_message(self):
                return NS(content=[NS(type="text", text="Hello there. Bye.")])
        try:
            b.client = NS(messages=NS(stream=lambda **k: Stream()))
            self.assertEqual(b.ask("hi", say=replies.Reply(e, brains._speakable)), "Hello there. Bye.")
            self.assertEqual(e.voice.parts, ["Hello there.", "Bye."])
            e.voice.parts.clear()

            class Slow(Stream):
                @property
                def text_stream(self):
                    yield "One. "
                    yield "Two"
                    e._cancelled = True
                    yield " three. "
                    yield " never. "
            b.client = NS(messages=NS(stream=lambda **k: Slow()))
            self.assertEqual(b.ask("hi", say=replies.Reply(e, brains._speakable)), "One. …")
            self.assertEqual(e.voice.parts, ["One."])
        finally:
            brains.persona, brains.context_block = real


class ClaudeCodeStopping(unittest.TestCase):
    def test_a_stop_while_it_connects_isnt_lost(self):
        """The package isn't needed for this: only the order of things."""
        import asyncio
        import types
        e, asked = FakeEngine(), []
        sdk = types.ModuleType("claude_agent_sdk")
        for n in ("AssistantMessage", "ResultMessage", "TextBlock", "ToolUseBlock"):
            setattr(sdk, n, type(n, (), {}))
        b = brains.ClaudeCodeBrain.__new__(brains.ClaudeCodeBrain)
        b.e, b.asked, b.last_used = e, [], 0

        async def client():
            e._cancelled = True  # you said stop meanwhile
            return types.SimpleNamespace(query=lambda p: asked.append(p))
        b._client_for_now = client
        real = (sys.modules.get("claude_agent_sdk"), brains.context_block)
        sys.modules["claude_agent_sdk"], brains.context_block = sdk, lambda *a, **k: ""
        try:
            self.assertEqual(asyncio.run(b._ask("hi", False)), "")
        finally:
            brains.context_block = real[1]
            if real[0] is None:
                del sys.modules["claude_agent_sdk"]
            else:
                sys.modules["claude_agent_sdk"] = real[0]
        self.assertEqual(asked, [])


class VoiceParts(unittest.TestCase):
    """The real voice thread, with a pretend speaker."""
    def setUp(self):
        self.real = voice.Voice._speak_kokoro
        self.spoken, self.gate, self.finished, self.events = [], threading.Event(), [], []
        self.gate.set()

        def speak(v, text):
            self.spoken.append(str(text))
            end = time.time() + 3
            while not self.gate.is_set() and not v.interrupt.is_set() and time.time() < end:
                time.sleep(0.01)
            return True
        voice.Voice._speak_kokoro = speak
        self.e = NS(cfg={"voice_engine": "mirage", "speak_replies": True}, _cmd_n=1, _last_reply=None, COMMON_LINES=[],
                    set_status=lambda *a: None, emit=lambda k, d=None: self.events.append((k, d)),
                    done_speaking=lambda: self.finished.append(1))
        self.v = voice.Voice(self.e)

    def tearDown(self):
        self.v.q.put(None)
        voice.Voice._speak_kokoro = self.real

    def worker(self, fn):
        t = threading.Thread(target=fn, name="mirage-worker")
        t.start()
        t.join(5)

    def test_it_doesnt_stop_listening_for_more_between_sentences(self):
        self.worker(lambda: self.v.say_part("One."))
        self.assertTrue(wait_for(lambda: self.spoken == ["One."] and self.v.q.empty()))
        time.sleep(0.5)
        self.assertTrue(self.v.speaking.is_set())  # the brain is still writing
        self.assertEqual(self.finished, [])
        self.worker(lambda: (self.v.say_part("Two."), self.v.end_parts()))
        self.assertTrue(wait_for(lambda: self.finished == [1]))
        self.assertEqual(self.spoken, ["One.", "Two."])
        self.assertFalse(self.v.speaking.is_set())
        self.assertEqual([d for k, d in self.events if k == "caption"], ["One.", "Two."])  # each subtitle as it's said

    def test_between_sentences_the_microphone_is_listened_to(self):
        self.gate.clear()
        self.worker(lambda: self.v.say_part("One."))
        self.assertTrue(wait_for(lambda: self.spoken == ["One."]))
        self.assertTrue(self.v.sounding())
        self.gate.set()
        self.assertTrue(wait_for(lambda: not self.v.sounding(), 2))  # the brain writes on, or uses a tool: you can be heard
        self.assertTrue(self.v.speaking.is_set())  # but the reply isn't over
        self.v.end_parts()
        self.assertTrue(wait_for(lambda: self.finished))
        self.gate.clear()
        self.worker(lambda: self.v.say("Hello."))
        self.assertTrue(self.v.sounding())  # an ordinary reply: from the moment it's queued
        self.gate.set()
        self.assertTrue(wait_for(lambda: len(self.finished) == 2))
        self.assertFalse(self.v.sounding())

    def test_a_reply_already_said_isnt_said_again(self):
        self.worker(lambda: (self.v.say_part("One."), self.v.say(replies.Spoken("One."))))
        self.assertTrue(wait_for(lambda: self.finished == [1]))
        self.assertEqual(self.spoken, ["One."])
        self.assertIn(("reply_end", (1, "One.")), self.events)
        self.assertNotIn("reply", [k for k, _ in self.events])
        self.assertEqual(self.e._last_reply, "One.")

    def test_cutting_it_off_drops_the_rest(self):
        self.gate.clear()
        self.worker(lambda: (self.v.say_part("One."), self.v.say_part("Two.")))
        self.assertTrue(wait_for(lambda: self.spoken == ["One."]))
        self.v.cut()
        self.worker(lambda: (self.v.say_part("Three."), self.v.end_parts()))
        self.assertTrue(wait_for(lambda: self.finished))
        time.sleep(0.2)
        self.assertEqual(self.spoken, ["One."])
        self.assertFalse(self.v.speaking.is_set())
        self.gate.set()
        self.e._cmd_n = 2
        self.worker(lambda: self.v.say("Hello."))  # the next reply is said as usual
        self.assertTrue(wait_for(lambda: self.spoken == ["One.", "Hello."]))

    def test_cutting_it_off_between_sentences(self):
        self.worker(lambda: self.v.say_part("One."))
        self.assertTrue(wait_for(lambda: self.spoken == ["One."] and self.v.current == ""))
        self.v.cut()
        self.assertTrue(wait_for(lambda: self.finished and not self.v.speaking.is_set()))
        self.e._cmd_n = 2
        self.worker(lambda: self.v.say("Hello."))
        self.assertTrue(wait_for(lambda: self.spoken == ["One.", "Hello."]))

    def test_subtitles_only(self):
        self.e.cfg["speak_replies"] = False
        self.worker(lambda: (self.v.say_part("One."), self.v.say(replies.Spoken("One."))))
        time.sleep(0.2)
        self.assertEqual((self.spoken, self.v.speaking.is_set()), ([], False))


class FakeSound:
    """sounddevice, as far as playing goes. Notes which thread opened, started and closed each stream."""
    class CallbackStop(Exception):
        pass

    class CallbackAbort(Exception):
        pass

    def __init__(self, broken=False):
        self.did, self.heard, self.ended, sd = [], [], [], self

        class OutputStream:
            def __init__(self, samplerate, channels, dtype, callback, finished_callback):
                self.callback, self.over = callback, finished_callback
                self.t = threading.Thread(target=self.run)
                sd.did.append(("open", threading.current_thread().name))

            def start(self):
                sd.did.append(("start", threading.current_thread().name))
                if broken:
                    raise RuntimeError("no speakers")
                self.t.start()

            def run(self):
                import numpy as np
                while True:
                    out = np.full((240, 1), 9, dtype=np.float32)
                    try:
                        self.callback(out, 240, None, None)
                        sd.heard.append(out[:, 0].copy())
                    except (sd.CallbackStop, sd.CallbackAbort) as ex:
                        sd.heard.append(out[:, 0].copy())
                        sd.ended.append(type(ex).__name__)
                        return self.over()
                    time.sleep(0.005)

            def close(self):
                sd.did.append(("close", threading.current_thread().name))
        self.OutputStream = OutputStream

    def stop(self, *a):
        self.did.append(("sd.stop", threading.current_thread().name))

    def __getattr__(self, name):
        if name.startswith("__"):  # import looks for these
            raise AttributeError(name)
        raise AssertionError(f"sounddevice.{name} shares its stream between threads")


class OneThreadPlays(unittest.TestCase):
    """Closing a stream while another thread is in it crashes all of Mirage (3.12.0, found by pressing Esc while it talked)."""
    TWO = "This is the first sentence, and it goes on for quite a while before it ends. " \
          "This is the second sentence, and it isn't short either, so it's made on its own."

    def setUp(self):
        import numpy as np
        self.assertEqual(len(speech.split_sentences(self.TWO)), 2)
        self.np, self.real = np, sys.modules.get("sounddevice")
        self.use(FakeSound())
        self.sp = speech.Speech.__new__(speech.Speech)
        self.sp.played, self.sp.last_error = collections.deque(maxlen=8), ""
        self.made = []
        self.sp.line = lambda text, *a: (self.made.append(text), (np.full(24000, 0.5, dtype=np.float32), 24000))[1]

    def tearDown(self):
        if self.real is None:
            sys.modules.pop("sounddevice", None)
        else:
            sys.modules["sounddevice"] = self.real

    def use(self, sd):
        self.sd = sys.modules["sounddevice"] = sd

    def talk(self, text, stop=None):
        t = threading.Thread(target=lambda: self.sp.speak(text, stop=stop), name="voice")
        t.start()
        return t

    def test_a_stop_from_elsewhere_never_touches_the_stream(self):
        stop = threading.Event()
        t = self.talk("One two three.", stop.is_set)
        self.assertTrue(wait_for(lambda: self.sd.heard))
        e = FakeEngine()
        e._cmd_n, e.cfg = 1, {}
        v = voice.Voice.__new__(voice.Voice)
        v.engine, v.interrupt, v.q, v.more = e, stop, queue.Queue(), threading.Event()
        v.cut()
        t.join(1)
        self.assertFalse(t.is_alive())  # right away: the sentence lasts a second
        self.assertEqual(self.sd.did, [("open", "voice"), ("start", "voice"), ("close", "voice")])
        self.assertEqual(self.sd.ended, ["CallbackAbort"])
        self.assertEqual(set(self.sd.heard[-1]), {0.0})  # silence, not leftovers

    def test_a_stop_while_the_next_sentence_is_made_is_heard_right_away(self):
        stop, going = threading.Event(), threading.Event()
        line = self.sp.line

        def slow(text, *a):
            if self.made:
                going.wait(3)
            return line(text, *a)
        self.sp.line = slow
        t = self.talk(self.TWO, stop.is_set)
        self.assertTrue(wait_for(lambda: self.sd.heard))
        stop.set()
        self.assertTrue(wait_for(lambda: self.sd.ended, 0.5))
        going.set()
        t.join(2)
        self.assertEqual([d for d, _ in self.sd.did], ["open", "start", "close"])
        self.assertEqual(len(self.made), 2)

    def test_all_of_it_is_played(self):
        self.talk("One two three.").join(3)
        heard = self.np.concatenate(self.sd.heard)
        self.assertEqual((int((heard == 0.5).sum()), int((heard == 9).sum())), (24000, 0))
        self.assertEqual(self.sd.ended, ["CallbackStop"])

    def test_the_stream_is_closed_when_the_next_sentence_fails(self):
        line = self.sp.line

        def second_fails(text, *a):
            if self.made:
                raise RuntimeError("gone")
            return line(text, *a)
        self.sp.line = second_fails
        failed = []

        def work():
            try:
                self.sp.speak(self.TWO)
            except RuntimeError as ex:
                failed.append(str(ex))
        t = threading.Thread(target=work, name="voice")
        t.start()
        t.join(3)
        self.assertEqual((failed, [d for d, _ in self.sd.did]), (["gone"], ["open", "start", "close"]))

    def test_no_speakers(self):
        self.use(FakeSound(broken=True))
        with self.assertRaises(RuntimeError):
            self.sp.speak("One two three.")
        self.assertEqual([d for d, _ in self.sd.did], ["open", "start", "close"])

    def test_trying_another_voice_replaces_the_one_playing(self):
        a = self.talk("One two three.")
        self.assertTrue(wait_for(lambda: self.sd.heard))
        b = self.talk("Four five six.")
        self.assertTrue(wait_for(lambda: self.sd.ended, 0.5))
        self.assertEqual(self.sd.ended, ["CallbackAbort"])
        a.join(3)
        b.join(3)
        self.assertEqual(self.sd.ended, ["CallbackAbort", "CallbackStop"])


class Stopping(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        e = self.e = mirage.Engine.__new__(mirage.Engine)
        self.said, self.events, self.cut = [], [], []
        e.cfg, e.running, e.mic_muted, e._cmd_n, e._last_reply = {"brain": "x", "follow_up": False}, True, False, 0, None
        e._cancel, e.busy, e._follow_lock, e._follow_pending, e.awaiting_until = threading.Event(), False, threading.Lock(), False, 0
        e._confirming, e.status, e.status_detail, e.mic_error = None, "listening", "", False
        e.cmd_q = queue.Queue()
        e.voice = NS(say=self.said.append, speaking=threading.Event(), cut=lambda: self.cut.append(1), say_part=lambda t: None)
        e.hands = NS(active=False, halt=lambda why="": self.cut.append("hands"), stopped=lambda: False)
        e.skillset = NS(waiting=lambda: False)
        e.chats = recall.ChatLog(self.dir / "c.db")
        e._listeners = [lambda k, d: self.events.append((k, d))]
        self.thinking, self.freed = threading.Event(), threading.Event()
        e.brains = {"x": NS(cancel=lambda: (self.cut.append("brain"), self.freed.set())), "off": NS()}

        def handle(text):
            if text.startswith("think"):
                self.thinking.set()
                self.freed.wait(5)
                e._last_reply = "Once upon a time …"
        e.handle = handle
        self.t = threading.Thread(target=e._worker, name="mirage-worker", daemon=True)
        self.t.start()

    def tearDown(self):
        self.e.running = False
        self.freed.set()
        self.e.cmd_q.put(None)
        self.t.join(3)
        self.e.chats = None
        shutil.rmtree(self.dir, ignore_errors=True)

    def busy(self):
        self.e.cmd_q.put("think about it")
        self.assertTrue(self.thinking.wait(2))

    def test_saying_stop_while_it_thinks(self):
        for said in ("Stop.", "cancel", "never mind", "Stop it", "be quiet", "stop please"):
            self.thinking.clear(), self.freed.clear(), self.cut.clear()
            self.busy()
            began = time.time()
            self.e._take(said, follow=False)
            self.assertTrue(wait_for(lambda: not self.e.busy), said)
            self.assertLess(time.time() - began, 1)
            self.assertIn("brain", self.cut)
            self.assertTrue(self.e.cmd_q.empty(), said)  # it isn't a command of its own

    def test_other_words_wait_their_turn(self):
        self.busy()
        for said in ("no", "thanks", "what time is it", "stop the music", "cancel my reminder"):
            self.e._take(said, follow=False)
        self.assertEqual((self.cut, self.e.cmd_q.qsize()), ([], 5))

    def test_typing_stop_and_the_button(self):
        self.busy()
        self.e.submit_text("Stop")
        self.assertTrue(wait_for(lambda: not self.e.busy))
        self.assertIn(("heard", "Stop"), self.events)
        self.thinking.clear(), self.freed.clear()
        self.busy()
        self.e.cancel()
        self.assertTrue(wait_for(lambda: not self.e.busy))

    def test_while_it_only_talks(self):
        self.e.voice.speaking.set()
        self.e._take("stop", follow=False)
        self.assertEqual(self.cut, [1])
        self.assertFalse(self.e.cancelled())  # there was nothing to cancel: the next command isn't stopped

    def test_the_next_command_isnt_stopped(self):
        self.busy()
        self.e.cancel()
        self.assertTrue(wait_for(lambda: not self.e.busy))
        self.thinking.clear(), self.freed.clear()
        self.busy()
        self.assertFalse(self.e.cancelled())

    def test_nothing_is_learned_from_what_was_stopped(self):
        self.busy()
        self.e.cancel()
        self.assertTrue(wait_for(lambda: not self.e.busy))
        rows = self.e.chats.recent(5)
        self.assertEqual([(r["you"], r["mirage"], r["learned"]) for r in rows], [("think about it", "Once upon a time …", 1)])

    def test_an_answer_said_over_a_question_isnt_a_stop(self):
        """On a headset you often say yes before Mirage has finished asking."""
        self.busy()
        self.e.voice.speaking.set()
        self.e.voice.interrupt = threading.Event()
        self.e.cfg["follow_up_seconds"] = 4
        self.e._confirming = (threading.Event(), {})
        self.e._barge_in()
        self.assertFalse(self.e.cancelled())
        self.assertNotIn("brain", self.cut)
        self.assertIn(1, self.cut)  # the question itself is cut off
        self.e._confirming = None
        self.e._barge_in()  # over anything else, it stops
        self.assertIn("brain", self.cut)

    def test_a_stopped_command_asks_nothing_more(self):
        self.e._cancel.set()
        self.assertIsNone(self.e.ask_user("Should I?", 5))
        self.assertEqual(self.said, [])

    def test_its_over_when_the_command_is_over(self):
        self.busy()
        self.e.cancel()
        self.assertTrue(wait_for(lambda: not self.e.busy and not self.e.cancelled()))  # nothing later thinks it was stopped

    def test_idle_stop_is_just_a_word(self):
        self.e._take("stop", follow=False)
        self.assertEqual(self.cut, [])

    def test_a_skills_question_still_gets_the_answer(self):
        self.e.skillset = NS(waiting=lambda: True)
        self.e.voice.speaking.set()
        self.e._take("stop", follow=True)
        self.assertEqual((self.cut, self.e.cmd_q.qsize()), ([], 1))


class StartingTheBrain(unittest.TestCase):
    def test_a_brain_thats_still_loading_is_waited_for(self):
        """Stopped while it was waking up: the next question waits for it instead of asking too early."""
        llm = local_brain.LocalLLM(log=lambda m: None)
        llm.proc, llm.key, llm.state, llm.port = NS(poll=lambda: None), "qwen3.5-9b", "starting", 1
        t = time.time()
        self.assertEqual(llm.start("qwen3.5-9b", timeout=30, stop=lambda: time.time() - t > 0.3)[0], False)
        self.assertLess(time.time() - t, 3)
        llm.state = "ready"
        self.assertEqual(llm.start("qwen3.5-9b"), (True, "Running"))


if __name__ == "__main__":
    unittest.main()
