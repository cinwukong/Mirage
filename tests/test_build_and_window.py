"""How Mirage is built and published, what its packages are, and the window's own buttons."""
import re
import shutil
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace as NS

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import skillstore  # noqa: E402


class Building(unittest.TestCase):
    def setUp(self):
        self.yml = (ROOT / ".github" / "workflows" / "build.yml").read_text(encoding="utf-8")
        self.jobs = {m.group(1): m.group(0) for m in re.finditer(r"^  (\w+):\n(?:(?:    .*)?\n)+", self.yml + "\n", re.M)}

    def test_the_tests_run_before_anything_is_built(self):
        ps1 = (ROOT / "installer" / "build.ps1").read_text(encoding="utf-8")
        self.assertIn("unittest discover -s tests", ps1)
        self.assertLess(ps1.index("unittest discover"), ps1.index('Step "Mirage.exe"'))

    def test_other_peoples_steps_are_fixed_to_one_version(self):
        uses = re.findall(r"uses: (\S+)", self.yml)
        self.assertTrue(uses)
        for u in uses:
            self.assertRegex(u, r"@[0-9a-f]{40}$")

    def test_only_publishing_may_change_the_repository(self):
        self.assertRegex(self.yml, r"(?m)^permissions:\n  contents: read")
        self.assertNotIn("contents: write", self.jobs["build"])
        self.assertIn("persist-credentials: false", self.jobs["build"])
        for name, job in self.jobs.items():
            if "contents: write" in job:  # nothing of other people's runs with that permission, GitHub's own aside
                self.assertEqual([u for u in re.findall(r"uses: (\S+?)/", job) if u != "actions"], [], name)

    def test_skills_go_live_only_after_the_build_passed(self):
        import mirage
        self.assertIn("/skills-live/skills/", mirage.skills_url({}))
        self.assertIn("refs/heads/skills-live", self.jobs["publish"])
        self.assertIn("needs: build", self.jobs["publish"])

    def test_every_package_has_a_fixed_version(self):
        lines = [line.split("#")[0].strip() for line in (ROOT / "requirements.txt").read_text(encoding="utf-8").splitlines()]
        lines = [line for line in lines if line]
        for line in lines:
            self.assertRegex(line, r"^[\w.-]+==[\w.]+(; sys_platform == \"win32\")?$")
        names = {re.split("==", line)[0].lower() for line in lines}
        for need in ("numpy", "sherpa-onnx", "vosk", "pywebview", "comtypes", "pythonnet", "anthropic"):
            self.assertIn(need, names)


class OneUpdateAtATime(unittest.TestCase):
    def test_clicking_twice_installs_once(self):
        import ui_web
        import updater
        runs, go, real = [], threading.Event(), updater.apply

        def apply(*a, **k):
            runs.append(1)
            go.wait(5)
            raise updater.UpdateError("just a test")
        updater.apply = apply
        before, real_log, ui_web.M.log = set(threading.enumerate()), ui_web.M.log, lambda m: None
        try:
            b = ui_web.Bridge(NS(engine=NS(cfg={}), push=lambda *a: None))
            b.install_update(), b.install_update()
            time.sleep(0.2)
            self.assertEqual(len(runs), 1)
            go.set()
            time.sleep(0.2)
            b.install_update()  # the first one is over: you can try again
            time.sleep(0.2)
            self.assertEqual(len(runs), 2)
        finally:
            go.set()
            for t in set(threading.enumerate()) - before:
                t.join(5)  # so nothing of this test reaches your own log
            updater.apply, ui_web.M.log = real, real_log


class CheckingForUpdates(unittest.TestCase):
    """The status next to the button never stays on "Checking…" once the check is over."""
    def check(self, answer):
        import ui_web
        import updater
        real = updater.check, updater.repo
        updater.check, updater.repo = (lambda repo: answer), (lambda cfg: "me/Mirage")
        pushed = []
        a = NS(engine=NS(cfg={}), update_available=None, push=lambda kind, data=None: pushed.append([kind, data]))
        before = set(threading.enumerate())
        try:
            ui_web.Bridge(a).check_updates()
            for t in set(threading.enumerate()) - before:
                t.join(5)
        finally:
            updater.check, updater.repo = real
        return a, [d for k, d in pushed if k == "progress" and d[0] == "updState"]

    def test_an_update_was_found(self):
        a, said = self.check(("3.15.0", True, ""))
        self.assertEqual(a.update_available, "3.15.0")
        self.assertEqual(said[-1][1:3], ["Mirage 3.15.0 is ready to install.", "ok"])

    def test_up_to_date_and_offline(self):
        self.assertEqual(self.check(("3.14.0", False, ""))[1][-1][1:3], ["You're up to date.", "ok"])
        self.assertEqual(self.check(("", False, "Couldn't reach GitHub."))[1][-1][1:3], ["Couldn't reach GitHub.", "bad"])


class BusyFolders(unittest.TestCase):
    """A virus scanner can hold a folder for a moment, and Windows then refuses to move it."""
    def setUp(self):
        import hashlib
        import json
        self.dir = Path(tempfile.mkdtemp())
        files = {"skill.json": b"{}", "skill.py": b"x = 1"}
        index = {"skills": [{"id": "apps", "name": "Apps", "version": "1", "files": [
            {"path": p, "size": len(d), "sha256": hashlib.sha256(d).hexdigest()} for p, d in files.items()]}]}
        files["index.json"] = json.dumps(index).encode()
        self.store = skillstore.Store(self.dir, lambda u: files[u.rsplit("/", 1)[1]], "https://x/", "9")
        self.real, self.refused = Path.rename, 0

    def tearDown(self):
        Path.rename = self.real
        shutil.rmtree(self.dir, ignore_errors=True)

    def refuse(self, times):
        real = self.real

        def rename(p, target):
            if self.refused < times:
                self.refused += 1
                raise PermissionError(5, "Access is denied")
            return real(p, target)
        Path.rename = rename

    def test_its_tried_again(self):
        self.refuse(2)
        self.assertEqual(self.store.install("apps")["version"], "1")
        self.assertTrue((self.dir / "apps" / "skill.py").exists())
        self.refused = 0
        self.refuse(1)
        self.store.install("apps")  # the same when there's an older one to replace
        self.assertTrue((self.dir / "apps" / "skill.py").exists())

    def test_but_not_for_ever(self):
        self.store.install("apps")
        self.refuse(1000)
        with self.assertRaises(skillstore.BadSkill):
            self.store.install("apps")
        self.assertTrue((self.dir / "apps" / "skill.py").exists())  # the working one is still there


class RemovingASkill(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.store = skillstore.Store(self.dir, None, "https://x/", "9")
        (self.dir / "calendar").mkdir()
        (self.store.data_dir("calendar") / "settings.json").write_text("{}")

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_a_damaged_record_doesnt_break_the_catalog(self):
        import json
        for text in ("[]", "null", "{broken", '"x"'):
            (self.dir / "calendar" / "installed.json").write_text(text)
            store = skillstore.Store(self.dir, lambda u: json.dumps({"skills": [{"id": "calendar", "version": "1"}]}).encode(),
                                     "https://x/", "9")
            self.assertEqual(store.installed(), {}, text)
            self.assertEqual(store.catalog()[0]["installed"], None, text)

    def test_your_data_can_stay(self):
        self.store.remove("calendar", keep_data=True)
        self.assertFalse((self.dir / "calendar").exists())
        self.assertTrue((self.dir / "_data" / "calendar" / "settings.json").exists())

    def test_or_go(self):
        self.store.remove("calendar")
        self.assertFalse((self.dir / "_data" / "calendar").exists())


if __name__ == "__main__":
    unittest.main()
