"""Adding skills (skillstore.Store): the catalog from the index, installing only files whose checksums match,
updating, and removing."""
import hashlib
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import skillstore  # noqa: E402

BASE = "https://example.test/skills/"


def entry(sid, version, files, **extra):
    return dict({"id": sid, "name": sid.title(), "version": version, "summary": "Does " + sid,
                 "files": [{"path": p, "sha256": hashlib.sha256(b).hexdigest(), "size": len(b)} for p, b in files.items()]},
                **extra)


class FakeWeb:
    """The skills folder of the repo, served from a dict. Counts what was downloaded."""
    def __init__(self):
        self.files, self.got = {}, []

    def publish(self, *entries, raw=None):
        self.files[BASE + "index.json"] = json.dumps({"v": 1, "skills": [e for e, _ in entries]}).encode()
        for e, files in entries:
            for p, b in files.items():
                self.files[BASE + e["id"] + "/" + p] = b
        for url, b in (raw or {}).items():
            self.files[url] = b

    def fetch(self, url):
        self.got.append(url)
        if url not in self.files:
            raise skillstore.Offline("no connection")
        return self.files[url]


class StoreTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.web = FakeWeb()
        self.store = skillstore.Store(self.dir, self.web.fetch, BASE, "3.2.0")
        self.v1 = {"skill.json": b'{"name": "Apps"}', "skill.py": b"VERSION = 1\n"}
        self.web.publish((entry("apps", "1.0.0", self.v1), self.v1))

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_the_catalog_lists_what_can_be_added(self):
        [s] = self.store.catalog()
        self.assertEqual((s["id"], s["version"], s["installed"], s["update"]), ("apps", "1.0.0", None, False))

    def test_an_added_skill_is_on_this_pc(self):
        self.store.install("apps")
        self.assertEqual((self.dir / "apps" / "skill.py").read_bytes(), b"VERSION = 1\n")
        self.assertEqual(self.store.installed()["apps"]["version"], "1.0.0")
        self.assertEqual(self.store.catalog()[0]["installed"], "1.0.0")

    def test_a_file_that_doesnt_match_its_checksum_is_never_installed(self):
        bad = dict(self.v1, **{"skill.py": b"import os  # changed on the way\n"})
        self.web.publish((entry("apps", "1.0.0", self.v1), bad))
        with self.assertRaises(skillstore.BadSkill):
            self.store.install("apps")
        self.assertNotIn("apps", self.store.installed())
        self.assertFalse((self.dir / "apps").exists())

    def test_a_failed_update_leaves_the_working_version(self):
        self.store.install("apps")
        v2 = dict(self.v1, **{"skill.py": b"VERSION = 2\n"})
        self.web.publish((entry("apps", "1.1.0", v2), dict(v2, **{"skill.py": b"tampered\n"})))
        with self.assertRaises(skillstore.BadSkill):
            self.store.install("apps")
        self.assertEqual((self.dir / "apps" / "skill.py").read_bytes(), b"VERSION = 1\n")
        self.assertEqual(self.store.installed()["apps"]["version"], "1.0.0")

    def test_names_that_could_reach_outside_the_skill_folder_are_refused(self):
        for sid, path in (("apps", "../evil.py"), ("apps", "sub/skill.py"), ("../apps", "skill.py"), ("Apps!", "skill.py")):
            files = {path: b"x"}
            self.web.publish((entry(sid, "1.0.0", files), {}))
            with self.assertRaises(skillstore.BadSkill, msg=(sid, path)):
                self.store.install(sid)
        self.assertEqual(list(self.dir.iterdir()), [])

    def test_a_skill_for_a_newer_mirage_waits(self):
        self.web.publish((entry("apps", "2.0.0", self.v1, min_mirage="3.3.0"), self.v1))
        [s] = self.store.catalog()
        self.assertFalse(s["fits"])
        with self.assertRaises(skillstore.BadSkill) as cm:
            self.store.install("apps")
        self.assertIn("3.3.0", str(cm.exception))

    def test_a_newer_version_is_offered_and_replaces_the_old_files(self):
        self.store.install("apps")
        v2 = {"skill.json": b'{"name": "Apps"}', "skill.py": b"VERSION = 2\n", "names.py": b"X = 1\n"}
        self.web.publish((entry("apps", "1.10.0", v2), v2))
        self.assertTrue(self.store.catalog()[0]["update"])  # 1.10 is newer than 1.0, not older
        self.store.install("apps")
        self.assertEqual((self.dir / "apps" / "skill.py").read_bytes(), b"VERSION = 2\n")
        self.assertTrue((self.dir / "apps" / "names.py").exists())
        self.assertFalse(self.store.catalog()[0]["update"])

    def test_settings_survive_an_update_and_go_with_a_removal(self):
        self.store.install("apps")
        data = self.store.data_dir("apps")
        (data / "settings.json").write_text('{"nicknames": {"mc": "minecraft"}}')
        self.store.install("apps")
        self.assertTrue((data / "settings.json").exists())
        self.store.remove("apps")
        self.assertNotIn("apps", self.store.installed())
        self.assertFalse((self.dir / "apps").exists())
        self.assertFalse(data.exists())

    def test_offline_says_so(self):
        web = FakeWeb()
        store = skillstore.Store(self.dir, web.fetch, BASE, "3.2.0")
        with self.assertRaises(skillstore.Offline):
            store.catalog()
        self.assertEqual(store.installed(), {})


if __name__ == "__main__":
    unittest.main()
