"""skills/index.json (the catalog) must match the skill files exactly, or no one can install them: rebuild it with
`python release_tool.py skills` after changing a skill. Also: every published skill loads and offers what it says."""
import hashlib
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import release_tool  # noqa: E402
import skillkit  # noqa: E402
import skillstore  # noqa: E402

SKILLS = ROOT / "skills"


class IndexTest(unittest.TestCase):
    def test_the_index_matches_every_skill_file(self):
        index = json.loads((SKILLS / "index.json").read_text(encoding="utf-8"))
        self.assertEqual(index, release_tool.build_skills_index(SKILLS), "Run: python release_tool.py skills")
        for entry in index["skills"]:
            for f in entry["files"]:
                data = (SKILLS / entry["id"] / f["path"]).read_bytes()
                self.assertNotIn(b"\r\n", data, f"{entry['id']}/{f['path']} has Windows line endings")
                self.assertEqual((len(data), hashlib.sha256(data).hexdigest()), (f["size"], f["sha256"]))

    def test_every_published_skill_installs_and_loads(self):
        files = {}
        for p in SKILLS.rglob("*"):
            if p.is_file():
                files["https://example.test/skills/" + p.relative_to(SKILLS).as_posix()] = p.read_bytes()
        d = Path(tempfile.mkdtemp())
        try:
            version = (ROOT / "version.txt").read_text(encoding="utf-8").strip()
            store = skillstore.Store(d, lambda url: files[url], "https://example.test/skills/", version)
            for s in store.catalog():
                store.install(s["id"])

            class Env:
                said = []
                def say(self, t): pass
                def start(self, t): pass
                def open_link(self, u): pass
                def choose(self, p, o): return None
                def log(self, m): Env.said.append(m)
                def foreground(self): return ""
            skills = skillkit.SkillSet(store, Env())
            skills.load()
            self.assertEqual(skills.problems(), {})
            self.assertEqual(sorted(skills.loaded), sorted(s["id"] for s in store.catalog()))
            skills.unload()
        finally:
            shutil.rmtree(d, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
