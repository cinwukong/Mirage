"""Mirage's own brain engine (local_brain.py): which build is there, and putting a newer one in place of an old one."""
import shutil
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace as NS

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import download  # noqa: E402
import local_brain as lb  # noqa: E402

WANT = int(lb.LLAMA_TAG.lstrip("b"))


class Engine(unittest.TestCase):
    def setUp(self):
        self.real = {n: getattr(lb, n) for n in ("HOME", "ENGINE_DIR", "SERVER", "_engine_downloads")}
        self.real_run, self.real_fetch = lb.subprocess.run, download.fetch
        self.home = Path(tempfile.mkdtemp())
        lb.HOME, lb.ENGINE_DIR = self.home, self.home / "llama"
        lb.SERVER = lb.ENGINE_DIR / "llama-server.exe"
        lb._BUILDS.clear()
        self.runs, self.says = [], f"version: 1.1.0-dev (build {WANT}, commit 09c141064)\nbuilt with Clang"
        lb.subprocess.run = self.fake_run
        self.zips = self.home / "zips"
        self.zips.mkdir()
        lb._engine_downloads = lambda log=None: [("engine.zip", "https://x/engine.zip", "sha")]
        download.fetch = self.fetch
        self.progress = []

    def tearDown(self):
        for n, v in self.real.items():
            setattr(lb, n, v)
        lb.subprocess.run, download.fetch = self.real_run, self.real_fetch
        lb._BUILDS.clear()
        shutil.rmtree(self.home, ignore_errors=True)

    def fake_run(self, args, **kw):
        self.runs.append(args)
        if isinstance(self.says, Exception):
            raise self.says
        return NS(returncode=0, stdout=self.says, stderr="")

    def fetch(self, url, dest, *a, **kw):
        if not (self.zips / Path(url).name).exists():
            raise OSError("no internet")
        Path(dest).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(self.zips / Path(url).name, dest)

    def engine(self, *files, where=None):
        d = where or lb.ENGINE_DIR
        d.mkdir(parents=True, exist_ok=True)
        for f in files:
            (d / f).write_text(f"old {f}", encoding="utf-8")

    def new_zip(self, *files):
        with zipfile.ZipFile(self.zips / "engine.zip", "w") as z:
            for f in files:
                z.writestr(f"build/{f}", f"new {f}")

    def test_which_build(self):
        self.assertIsNone(lb.engine_build())  # none there
        self.engine("llama-server.exe")
        self.assertEqual(lb.engine_build(), WANT)
        self.assertEqual(lb.engine_build(), WANT)
        self.assertEqual(len(self.runs), 1)  # asked once
        self.assertEqual(self.runs[0][1:], ["--version"])
        self.assertFalse(lb.engine_old())

    def test_an_older_build(self):
        self.engine("llama-server.exe")
        self.says = "version: 4567 (abcdef0)\nbuilt with MSVC"
        self.assertEqual(lb.engine_build(), 4567)
        self.assertTrue(lb.engine_old())

    def test_when_it_cant_tell(self):
        self.engine("llama-server.exe")
        for says in ("something else", OSError("blocked")):
            lb._BUILDS.clear()
            self.says = says
            self.assertIsNone(lb.engine_build())
            self.assertFalse(lb.engine_old())  # it never asks to download for nothing

    def test_updating(self):
        self.engine("llama-server.exe", "ggml-cuda.dll", "old-only.dll")
        self.says = "version: 4567 (abcdef0)"
        self.assertTrue(lb.engine_old())
        self.new_zip("llama-server.exe", "ggml-cuda.dll")
        self.says = f"version: {WANT} (09c1410)"
        stopped = []
        ok, msg = lb.update_engine(self.progress.append, stop=lambda: stopped.append(1))
        self.assertTrue(ok, msg)
        self.assertEqual(sorted(p.name for p in lb.ENGINE_DIR.iterdir()), ["ggml-cuda.dll", "llama-server.exe"])
        self.assertEqual(lb.SERVER.read_text(encoding="utf-8"), "new llama-server.exe")
        self.assertEqual(stopped, [1])
        self.assertFalse(lb.engine_old())
        self.assertEqual(sorted(p.name for p in self.home.iterdir()), ["llama", "zips"])  # nothing left over

    def test_a_failed_download_keeps_the_old_one(self):
        self.engine("llama-server.exe", "ggml-cuda.dll")
        ok, msg = lb.update_engine(self.progress.append)
        self.assertFalse(ok)
        self.assertIn("old one still works", msg)
        self.assertEqual(lb.SERVER.read_text(encoding="utf-8"), "old llama-server.exe")
        self.assertEqual(sorted(p.name for p in self.home.iterdir()), ["llama", "zips"])

    def test_a_download_without_the_server_keeps_the_old_one(self):
        self.engine("llama-server.exe")
        self.new_zip("readme.txt")
        ok, msg = lb.update_engine(self.progress.append)
        self.assertFalse(ok)
        self.assertEqual(lb.SERVER.read_text(encoding="utf-8"), "old llama-server.exe")

    def test_files_in_use_put_the_old_one_back(self):
        self.engine("llama-server.exe")
        self.new_zip("llama-server.exe")
        real_rename, calls = lb._rename, []

        def rename(a, b):
            calls.append((Path(a).name, Path(b).name))
            if Path(a).name == "llama.new":
                raise PermissionError("in use")
            real_rename(a, b)
        lb._rename = rename
        try:
            ok, msg = lb.update_engine(self.progress.append)
        finally:
            lb._rename = real_rename
        self.assertFalse(ok)
        self.assertEqual(lb.SERVER.read_text(encoding="utf-8"), "old llama-server.exe")
        self.assertEqual(sorted(p.name for p in self.home.iterdir()), ["llama", "zips"])


if __name__ == "__main__":
    unittest.main()
