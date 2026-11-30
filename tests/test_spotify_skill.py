"""The Spotify skill (skills/spotify/skill.py): saved playlists, "play ...", pause/skip only when Spotify is what's
playing, shuffle, repeat, like, what's playing, its Playlists page and its tools. Spotify itself is a fake here."""
import importlib.util
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import skillkit  # noqa: E402

spec = importlib.util.spec_from_file_location("spotify_skill", ROOT / "skills" / "spotify" / "skill.py")
spotify_skill = importlib.util.module_from_spec(spec)
spec.loader.exec_module(spotify_skill)

CHILL = "https://open.spotify.com/playlist/37i9dQZF1DX4WYpdgoIcn6?si=abc"


class FakeSpotify:
    """Spotify as the skill sees it, recorded."""
    def __init__(self, running=True, song=""):
        self.is_running, self.song, self.did = running, song, []
        self.button = True  # the green play button is found
        self.is_installed = True

    def running(self):
        return self.is_running

    def installed(self):
        return self.is_installed

    def playing(self):
        return None if not self.is_running else bool(self.song)

    def now_playing(self):
        return self.song

    def open_uri(self, uri):
        self.did.append(("open", uri))
        self.is_running = True

    def press_play_button(self):
        self.did.append(("button",))
        if self.button:
            self.song = "Some Artist - Some Song"
        return self.button

    def media(self, action):
        self.did.append(("media", action))
        if action == "pause":
            self.song = ""
        elif action == "play":
            self.song = "Some Artist - Some Song"

    def press(self, keys):
        self.did.append(("keys", keys))
        return self.is_running


class Helpers:
    def __init__(self, folder):
        self.data_dir = Path(folder)
        self.settings = skillkit.Settings(self.data_dir / "settings.json")

    def log(self, msg):
        pass


class SpotifyTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.m = Helpers(self.dir)
        self.m.settings.set("playlists", {"chill": CHILL})
        self.sp = FakeSpotify()
        self.skill = spotify_skill.Skill(self.m, player=self.sp)

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def run_claim(self, text):
        c = self.skill.claim(text)
        return None if c is None else c[1]()

    def test_a_saved_playlist_starts(self):
        for said in ("play my chill playlist", "switch to chill", "put on chill"):
            self.sp.did.clear()
            self.assertEqual(self.skill.claim(said)[0], 3, said)
            self.assertEqual(self.run_claim(said), "Playing chill.")
            self.assertEqual(self.sp.did[:2], [("open", "spotify:playlist:37i9dQZF1DX4WYpdgoIcn6"), ("button",)])

    def test_play_anything_searches_spotify_and_starts_it(self):
        self.assertEqual(self.skill.claim("play lofi beats")[0], 1)  # a game or your own words may own it instead
        self.assertEqual(self.skill.claim("play lofi beats on spotify")[0], 3)
        self.assertEqual(self.run_claim("play lofi beats on spotify"), "Playing lofi beats on Spotify.")
        self.assertEqual(self.sp.did[0], ("open", "spotify:search:lofi%20beats"))
        self.sp.button = False
        self.assertEqual(self.run_claim("play rain sounds"), "Here's rain sounds on Spotify. Press play on the one you want.")

    def test_play_anything_only_when_spotify_is_on_this_pc(self):
        self.sp.is_running, self.sp.is_installed = False, False
        self.assertIsNone(self.skill.claim("play lofi beats"))           # YouTube, as without the skill
        self.assertEqual(self.run_claim("play my chill playlist"), "Playing chill.")  # a saved one still opens

    def test_media_words_after_play_are_controls_not_searches(self):
        self.sp.song = "Artist - Song"
        self.assertEqual(self.run_claim("play the next song"), "")
        self.assertEqual(self.sp.did[-1], ("media", "next"))
        for said in ("play it", "play pause"):
            self.assertIsNone(self.skill.claim(said), said)

    def test_loose_words_arent_taken(self):
        self.sp.song = "Artist - Song"
        for said in ("stop this", "turn off", "go back", "last"):
            self.assertIsNone(self.skill.claim(said), said)
        self.sp.song = ""  # open but paused: a bare "repeat" or "shuffle" might mean something else
        for said in ("repeat", "shuffle"):
            self.assertIsNone(self.skill.claim(said), said)
        self.assertEqual(self.run_claim("stop the music on spotify"), "It's already paused.")

    def test_a_playlist_whose_name_starts_with_my(self):
        self.m.settings.set("playlists", {"my mix": CHILL})
        self.assertEqual(self.run_claim("play my mix"), "Playing my mix.")

    def test_spotify_open_but_its_window_unreachable(self):
        self.sp.song = "Artist - Song"
        self.sp.press = lambda keys: False
        self.assertIn("couldn't reach Spotify's window", self.run_claim("shuffle"))

    def test_not_for_youtube_or_roblox(self):
        for said in ("play lofi on youtube", "playtest", "play test", "play"):
            self.assertIsNone(self.skill.claim(said), said)

    def test_pause_and_skip_only_when_spotify_is_what_plays(self):
        self.sp.song = "Artist - Song"
        self.assertEqual(self.run_claim("pause"), "Paused.")
        self.assertEqual(self.sp.did[-1], ("media", "pause"))
        self.assertIsNone(self.skill.claim("pause"))         # nothing playing on Spotify: the video in the browser, say
        self.assertIsNone(self.skill.claim("next song"))
        self.assertEqual(self.run_claim("pause spotify"), "It's already paused.")
        self.sp.song = "Artist - Song"
        self.assertEqual(self.run_claim("skip this song"), "")
        self.assertEqual(self.sp.did[-1], ("media", "next"))

    def test_resume(self):
        self.assertEqual(self.run_claim("play the music"), "Playing.")
        self.assertEqual(self.sp.did[-1], ("media", "play"))
        self.assertEqual(self.run_claim("resume spotify"), "It's already playing.")

    def test_play_spotify_opens_it_when_its_closed(self):
        self.sp.is_running = False
        self.assertEqual(self.run_claim("play spotify"), "Playing.")
        self.assertEqual(self.sp.did[0], ("open", "spotify:"))

    def test_shuffle_repeat_and_like_are_spotifys_own_keys(self):
        self.sp.song = "Artist - Song"
        self.assertEqual(self.run_claim("shuffle"), "Shuffle switched.")
        self.assertEqual(self.run_claim("turn on repeat"), "Repeat switched.")
        self.assertEqual(self.run_claim("like this song"), "Done: I pressed like in Spotify.")
        self.assertEqual([d for d in self.sp.did if d[0] == "keys"], [("keys", "ctrl+s"), ("keys", "ctrl+r"), ("keys", "alt+shift+b")])
        self.sp.is_running = False
        self.assertIsNone(self.skill.claim("shuffle"))
        self.assertEqual(self.run_claim("shuffle spotify"), "Spotify isn't open.")

    def test_whats_playing(self):
        self.sp.song = "Daft Punk - One More Time"
        self.assertEqual(self.run_claim("what's playing"), "This is Daft Punk - One More Time.")
        self.sp.song = ""
        self.assertEqual(self.run_claim("what song is this"), "Nothing's playing on Spotify.")
        self.sp.is_running = False
        self.assertIsNone(self.skill.claim("what's playing"))

    def test_the_playlists_page_adds_and_removes(self):
        page = self.skill.action("add", {"name": "Workout", "link": "https://open.spotify.com/playlist/AbC123xyz"})
        self.assertIn("workout", [i["key"] for i in page["items"]])
        self.assertIn("doesn't look", self.skill.action("add", {"name": "x", "link": "https://example.com"}))
        self.skill.action("remove", {"key": "chill"})
        self.assertEqual([i["key"] for i in self.skill.page("playlists")["items"]], ["workout"])
        self.assertEqual(self.run_claim("play workout"), "Playing workout.")

    def test_the_brain_can_use_spotify(self):
        names = [t[0] for t in self.skill.tools()]
        self.assertEqual(names, ["spotify_play", "spotify_control", "spotify_now_playing"])
        self.assertIn("chill", self.skill.tools()[0][1])  # the saved playlists are in the description
        self.assertEqual(self.skill.run_tool("spotify_play", {"query": "chill"}), "Playing chill.")
        self.assertEqual(self.skill.run_tool("spotify_control", {"action": "shuffle"}), "Shuffle switched.")
        self.assertIn("isn't one", self.skill.run_tool("spotify_control", {"action": "explode"}))


class FakeApi:
    """Spotify's Web API, connected, recorded. fail=True: it errors, so the skill must fall back."""
    def __init__(self):
        self.did, self.fail, self.shuffled = [], False, False

    def connected(self):
        return True

    def _do(self, *what):
        if self.fail:
            raise spotify_skill.ApiError("offline")
        self.did.append(what)

    def play(self, uri): self._do("play", uri)
    def resume(self): self._do("resume")
    def pause(self): self._do("pause")
    def skip(self, forward=True): self._do("next" if forward else "previous")
    def volume(self, change): self._do("volume", change)

    def shuffle(self):
        self._do("shuffle")
        self.shuffled = not self.shuffled
        return self.shuffled

    def repeat(self):
        self._do("repeat")
        return True

    def like(self):
        self._do("like")
        return "already"

    def now_playing(self):
        self._do("now")
        return "Daft Punk - One More Time"

    def search(self, what):
        self._do("search", what)
        return None if what == "nothing at all" else ("spotify:track:abc", "One More Time by Daft Punk")


class Connected(unittest.TestCase):
    """With the Web API everything happens in the background: no window, no clicks."""
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.m = Helpers(self.dir)
        self.m.settings.set("playlists", {"chill": CHILL})
        self.sp, self.api = FakeSpotify(song="Artist - Song"), FakeApi()
        self.skill = spotify_skill.Skill(self.m, player=self.sp, api=self.api)

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def say(self, text):
        return self.skill.claim(text)[1]()

    def test_everything_goes_through_the_api_and_nothing_is_clicked(self):
        self.assertEqual(self.say("play my chill playlist"), "Playing chill.")
        self.assertEqual(self.say("play one more time"), "Playing One More Time by Daft Punk.")
        self.assertEqual(self.say("pause"), "Paused.")
        self.assertEqual(self.say("shuffle spotify"), "Shuffle on.")
        self.assertEqual(self.say("like this song"), "It's already in your Liked Songs.")
        self.assertEqual(self.say("what's playing"), "This is Daft Punk - One More Time.")
        self.assertEqual(self.say("turn spotify up"), "")
        self.assertIn(("play", "spotify:playlist:37i9dQZF1DX4WYpdgoIcn6"), self.api.did)
        self.assertIn(("volume", 15), self.api.did)
        self.assertFalse([d for d in self.sp.did if d[0] in ("button", "keys", "media", "open")])  # no window used

    def test_nothing_found_says_so(self):
        self.assertEqual(self.say("play nothing at all on spotify"), "I couldn't find nothing at all on Spotify.")

    def test_when_the_api_fails_the_old_way_takes_over(self):
        self.api.fail = True
        self.assertEqual(self.say("play my chill playlist"), "Playing chill.")
        self.assertEqual(self.sp.did[:2], [("open", "spotify:playlist:37i9dQZF1DX4WYpdgoIcn6"), ("button",)])
        self.sp.song = "Artist - Song"
        self.assertEqual(self.say("shuffle"), "Shuffle switched.")

    def test_the_page_offers_connecting(self):
        api = spotify_skill.WebApi(self.m, self.sp)
        skill = spotify_skill.Skill(self.m, player=self.sp, api=api)
        self.assertEqual(skill.page("playlists")["actions"][0]["id"], "connect")
        self.assertIn("Client ID", skill.action("connect", {}))  # none pasted yet: it says what to do first


class WebApiParsing(unittest.TestCase):
    def test_search_picks_a_song_or_the_playlist_you_asked_for(self):
        d = Path(tempfile.mkdtemp())
        try:
            api = spotify_skill.WebApi(Helpers(d), FakeSpotify())
            asked = []

            def call(method, path, body=None):
                asked.append(path)
                kind = "playlists" if "type=playlist" in path else "tracks"
                return {kind: {"items": [{"uri": "spotify:x:1", "name": "Lofi Beats",
                                          "artists": [{"name": "Chill Cow"}]}]}}
            api.call = call
            self.assertEqual(api.search("lofi beats"), ("spotify:x:1", "Lofi Beats by Chill Cow"))
            self.assertEqual(api.search("lofi playlist"), ("spotify:x:1", "Lofi Beats"))
            self.assertIn("type=playlist", asked[-1])
            self.assertIn("q=lofi", asked[-1])
        finally:
            shutil.rmtree(d, ignore_errors=True)


class LinksAndButton(unittest.TestCase):
    def test_spotify_links_become_app_links(self):
        self.assertEqual(spotify_skill.to_uri(CHILL), "spotify:playlist:37i9dQZF1DX4WYpdgoIcn6")
        self.assertEqual(spotify_skill.to_uri("https://open.spotify.com/intl-sv/album/1A2b3C"), "spotify:album:1A2b3C")
        self.assertEqual(spotify_skill.to_uri("https://example.com/playlist/x"), "")
        for uri in ("spotify:playlist:37i9dQZF1DX4WYpdgoIcn6", "spotify:search:lofi%20beats", "spotify:"):
            self.assertTrue(skillkit.launch_target_ok(uri), uri)
        self.assertFalse(skillkit.launch_target_ok("spotify:search:x\" & calc"))

    def test_the_round_green_play_button_is_found_and_square_album_art_isnt(self):
        from PIL import Image, ImageDraw
        img = Image.new("RGB", (400, 300), (18, 18, 18))
        d = ImageDraw.Draw(img)
        d.rectangle((20, 20, 180, 180), fill=(30, 215, 96))   # green album art: big and square
        d.ellipse((250, 200, 306, 256), fill=(30, 215, 96))   # the play button: round
        x, y = spotify_skill.locate_button(img)
        self.assertTrue(250 <= x <= 306 and 200 <= y <= 256, (x, y))


if __name__ == "__main__":
    unittest.main()
