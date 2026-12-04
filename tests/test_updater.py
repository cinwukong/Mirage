"""Checking for updates and downloading them (updater.py), against a pretend GitHub."""
import hashlib
import io
import json
import shutil
import sys
import tempfile
import unittest
import urllib.error
import zipfile
from pathlib import Path
from types import SimpleNamespace as NS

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


class Packages(unittest.TestCase):
    """Going back to the old version (or not installing the new one) puts back the packages it was made with."""
    def setUp(self):
        self.real = {n: getattr(updater, n) for n in ("APP", "BACKUP", "PENDING", "STAGE", "_log", "find_update", "selftest", "read_version")}
        self.real_run, self.real_pending = updater.subprocess.run, updater.mark_pending
        self.dir = Path(tempfile.mkdtemp())
        updater.APP, updater.BACKUP, updater.STAGE = self.dir / "app", self.dir / "app.old", self.dir / "update"
        updater.PENDING = self.dir / "update-pending.json"
        self.logs, self.runs, self.pip_fails = [], [], False
        updater._log = self.logs.append
        updater.subprocess.run = self.fake_run
        for d, reqs in ((updater.APP, "a==2\n"), (updater.BACKUP, "a==1\n")):
            d.mkdir()
            (d / "requirements.txt").write_text(reqs, encoding="utf-8")
            (d / "mirage_app.py").write_text(f"# {reqs}", encoding="utf-8")

    def tearDown(self):
        for n, v in self.real.items():
            setattr(updater, n, v)
        updater.subprocess.run = self.real_run
        shutil.rmtree(self.dir, ignore_errors=True)

    def fake_run(self, args, **kw):
        req = Path(args[args.index("-r") + 1])
        self.runs.append(req.read_text(encoding="utf-8"))
        return NS(returncode=1 if self.pip_fails else 0, stdout="", stderr="ERROR: no internet" if self.pip_fails else "")

    def test_going_back_puts_back_its_packages(self):
        updater.mark_pending("3.13.0", "3.14.0")
        self.assertTrue(updater.rollback("it crashed"))
        self.assertEqual((updater.APP / "requirements.txt").read_text(encoding="utf-8"), "a==1\n")
        self.assertEqual(self.runs, ["a==1\n"])

    def test_the_same_packages_need_nothing(self):
        (updater.BACKUP / "requirements.txt").write_text("a==2\n", encoding="utf-8")
        self.assertTrue(updater.rollback("it crashed"))
        self.assertEqual(self.runs, [])

    def test_offline_it_still_goes_back(self):
        self.pip_fails = True
        self.assertTrue(updater.rollback("it crashed"))
        self.assertEqual((updater.APP / "mirage_app.py").read_text(encoding="utf-8"), "# a==1\n")
        self.assertTrue(any("packages" in m and "no internet" in m for m in self.logs), self.logs)

    def release(self):
        """Version 9.9.9 with new packages, zipped as release_tool makes it: its files at the top."""
        blob = io.BytesIO()
        with zipfile.ZipFile(blob, "w") as z:
            for name, text in (("version.txt", "9.9.9"), ("requirements.txt", "a==3\n"), ("mirage_app.py", "# new")):
                z.writestr(name, text)
        blob = blob.getvalue()
        man = dict(MAN, size=len(blob), sha256=hashlib.sha256(blob).hexdigest())
        updater.find_update = lambda repo: (man, lambda size, on_bytes: blob)
        updater.read_version = lambda: "3.13.0"

    def test_a_new_version_that_fails_its_check_puts_back_the_packages(self):
        self.release()

        def fails(root):
            raise updater.UpdateError("The new version didn't pass its self-check, so nothing was changed (x).")
        updater.selftest = fails
        with self.assertRaises(updater.UpdateError):
            updater.apply("me/Mirage")
        self.assertEqual(self.runs, ["a==3\n", "a==2\n"])  # the new packages, then the ones it has back
        self.assertEqual((updater.APP / "mirage_app.py").read_text(encoding="utf-8"), "# a==2\n")
        self.assertEqual(sorted(p.name for p in self.dir.iterdir()), ["app", "app.old"])  # nothing left over

    def test_an_update_brings_nothing_extra(self):
        self.release()
        updater.selftest = lambda root: None
        updater.mark_pending = lambda old, new: None
        try:
            updater.apply("me/Mirage")
        finally:
            updater.mark_pending = self.real_pending
        self.assertEqual(sorted(p.name for p in updater.APP.iterdir()), ["mirage_app.py", "requirements.txt", "version.txt"])
        self.assertEqual(self.runs, ["a==3\n"])


if __name__ == "__main__":
    unittest.main()
