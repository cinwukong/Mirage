"""Checking for updates and downloading them (updater.py), against a pretend GitHub."""
import io
import json
import sys
import unittest
import urllib.error
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import updater  # noqa: E402

MAN = {"name": "mirage", "version": "9.9.9", "file": "mirage-app-9.9.9.zip", "size": 10, "sha256": "a" * 64}
LATEST = "https://github.com/me/Mirage/releases/latest/download/mirage-update.json"


def http_error(code, **headers):
    return urllib.error.HTTPError("u", code, "no", headers, io.BytesIO(b""))


class Updates(unittest.TestCase):
    def setUp(self):
        self.real = {n: getattr(updater, n) for n in ("_get", "TOKEN", "why_off", "read_version")}
        updater.TOKEN, updater.why_off, updater.read_version = "", lambda: "", lambda: "3.9.1"
        self.urls, self.answers = [], {LATEST: json.dumps(MAN).encode()}
        updater._get = self.get

    def tearDown(self):
        for n, v in self.real.items():
            setattr(updater, n, v)

    def get(self, url, **kw):
        self.urls.append(url)
        a = self.answers.get(url, http_error(404))
        if isinstance(a, Exception):
            raise a
        return a

    def test_checking_doesnt_use_the_limited_api(self):
        self.assertEqual(updater.check("me/Mirage"), ("9.9.9", True, ""))
        self.assertEqual(self.urls, [LATEST])

    def test_up_to_date_nothing_there_and_offline(self):
        updater.read_version = lambda: "9.9.9"
        self.assertEqual(updater.check("me/Mirage"), ("9.9.9", False, ""))
        self.answers.clear()
        self.assertIn("No update", updater.check("me/Mirage")[2])
        self.answers[LATEST] = OSError("offline")
        self.assertIn("Couldn't reach GitHub", updater.check("me/Mirage")[2])
        self.answers[LATEST] = b"<html>"
        self.assertIn("malformed", updater.check("me/Mirage")[2])

    def test_too_many_requests_says_when_to_try_again(self):
        self.answers[LATEST] = http_error(429, **{"X-RateLimit-Reset": "1796230800"})
        self.assertRegex(updater.check("me/Mirage")[2], r"Try again after \d\d:\d\d")
        self.answers[LATEST] = http_error(403)
        self.assertIn("Try again later", updater.check("me/Mirage")[2])

    def test_the_download_is_the_version_the_manifest_names(self):
        got = updater.find_update("me/Mirage")
        self.assertEqual(got[0], MAN)
        self.answers["https://github.com/me/Mirage/releases/download/v9.9.9/mirage-app-9.9.9.zip"] = b"zip"
        self.assertEqual(got[1](10, None), b"zip")

    def test_a_private_repository_with_a_key_still_goes_through_the_api(self):
        updater.TOKEN = "key"
        base = "https://api.github.com/repos/me/Mirage/releases/"
        self.answers[base + "latest"] = json.dumps({"tag_name": "v9.9.9", "assets": [
            {"name": "mirage-update.json", "url": base + "assets/1"}, {"name": MAN["file"], "url": base + "assets/2"}]}).encode()
        self.answers[base + "assets/1"], self.answers[base + "assets/2"] = json.dumps(MAN).encode(), b"zip"
        self.assertEqual(updater.check("me/Mirage"), ("9.9.9", True, ""))
        self.assertEqual(updater.find_update("me/Mirage")[1](10, None), b"zip")
        self.assertNotIn(LATEST, self.urls)


if __name__ == "__main__":
    unittest.main()
