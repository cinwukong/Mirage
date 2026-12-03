"""
Adding skills: the catalog, and installing, updating and removing skills on this PC.

The catalog is skills/index.json in the Mirage repo: for each skill its id, name, version, summary, the oldest Mirage
it works with (min_mirage) and every file with its SHA-256 and size. A skill is only installed when every file it
downloads matches the index; files are written to a staging folder first, so a failed download or update never leaves
a half-installed skill behind. See docs/adr/0001-skills-are-trusted-python.md for what this protects against and what
it doesn't.

On this PC (folder = %LOCALAPPDATA%\\Mirage\\skills):
    <id>\\                the skill's files, plus installed.json (what was installed)
    _data\\<id>\\         its settings and caches: kept through updates, removed with the skill
"""

import hashlib
import json
import re
import shutil
import time
from pathlib import Path

ID = re.compile(r"[a-z][a-z0-9_]{0,30}")
FILE = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,60}")  # a plain file name: no folders, no ".."
MAX_FILE, MAX_SKILL = 2_000_000, 10_000_000
RECORD = "installed.json"


class Offline(Exception):
    """The catalog or a file couldn't be downloaded."""


class BadSkill(Exception):
    """A skill that can't be installed, with the reason in words."""


def version_tuple(v) -> tuple:
    return tuple(int(x) for x in re.findall(r"\d+", str(v or "0")))


def https_fetch(url: str, timeout=20) -> bytes:
    """The real download (Store's fetch): HTTPS only. Any failure is Offline."""
    import urllib.request
    if not url.startswith("https://"):
        raise Offline("Only HTTPS downloads are allowed.")
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mirage"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.read(MAX_SKILL + 1)
    except Exception as e:
        raise Offline(str(e)) from e


def move(src: Path, dest: Path):
    """Rename a folder, trying again for a second when Windows refuses (a virus scanner is looking at it)."""
    for attempt in range(10):
        try:
            return src.rename(dest)
        except PermissionError:
            if attempt == 9:
                raise
            time.sleep(0.1)


class Store:
    def __init__(self, folder, fetch, base_url: str, mirage_version: str):
        """fetch(url) -> bytes, raising Offline. base_url ends with "/": index.json and <id>/<file> are under it."""
        self.folder = Path(folder)
        self.fetch = fetch
        self.base = base_url
        self.mine = version_tuple(mirage_version)

    # ---- what's here and what can be added ----
    def installed(self) -> dict:
        """{id: what was installed: id, name, version, summary, ...} for every skill on this PC."""
        out = {}
        if not self.folder.is_dir():
            return out
        for d in self.folder.iterdir():
            rec = d / RECORD
            if d.is_dir() and ID.fullmatch(d.name) and rec.is_file():
                try:
                    record = json.loads(rec.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    continue
                if isinstance(record, dict):  # (anything else is damaged: the skill can be added again)
                    out[d.name] = record
        return out

    def _index(self) -> list:
        try:
            data = json.loads(self.fetch(self.base + "index.json").decode("utf-8"))
        except ValueError as e:
            raise Offline(f"The skill list couldn't be read: {e}") from e
        return [s for s in data.get("skills", []) if isinstance(s, dict)]

    def catalog(self) -> list:
        """Every skill that can be added: its index entry plus installed (the version here, or None), update (a newer
        one is available) and fits (it works with this Mirage). Raises Offline."""
        here = self.installed()
        out = []
        for s in self._index():
            mine = here.get(s.get("id"), {}).get("version")
            fits = version_tuple(s.get("min_mirage")) <= self.mine
            out.append(dict(s, installed=mine, fits=fits,
                            update=bool(mine) and fits and version_tuple(s.get("version")) > version_tuple(mine)))
        return out

    def data_dir(self, skill_id: str) -> Path:
        """Where a skill keeps its settings and caches (made when asked for)."""
        if not ID.fullmatch(skill_id or ""):
            raise BadSkill("That isn't a skill's name.")
        d = self.folder / "_data" / skill_id
        d.mkdir(parents=True, exist_ok=True)
        return d

    # ---- adding, updating, removing ----
    def install(self, skill_id: str) -> dict:
        """Download and install (or update) a skill. Every file must match the index. Returns what was installed.
        Raises Offline, or BadSkill with the reason."""
        entry = next((s for s in self._index() if s.get("id") == skill_id), None)
        if entry is None:
            raise BadSkill("That skill isn't in the catalog.")
        if not ID.fullmatch(str(skill_id)):
            raise BadSkill("That skill's name isn't allowed.")
        need = entry.get("min_mirage")
        if version_tuple(need) > self.mine:
            raise BadSkill(f"It needs Mirage {need} or newer. Update Mirage first.")
        files = entry.get("files") or []
        try:
            if not isinstance(files, list) or not files or sum(int(f.get("size", 0)) for f in files) > MAX_SKILL:
                raise BadSkill("That skill's files don't look right.")
            for f in files:
                p = str(f.get("path", ""))
                if not FILE.fullmatch(p) or ".." in p or p == RECORD:
                    raise BadSkill(f"That skill has a file name that isn't allowed ({p!r}).")
                if not re.fullmatch(r"[0-9a-f]{64}", str(f.get("sha256", ""))) or not 0 <= int(f.get("size", -1)) <= MAX_FILE:
                    raise BadSkill(f"That skill's list of files is broken ({p}).")
        except (TypeError, ValueError, AttributeError) as e:
            raise BadSkill(f"That skill's list of files is broken: {e}") from e

        # download everything and check it before anything is written
        got = {}
        for f in files:
            data = self.fetch(self.base + skill_id + "/" + f["path"])
            if len(data) != int(f["size"]) or hashlib.sha256(data).hexdigest() != f["sha256"]:
                raise BadSkill(f"{f['path']} didn't match the catalog, so nothing was installed. Try again later.")
            got[f["path"]] = data

        stage = self.folder / "_staging" / skill_id
        old = self.folder / "_old" / skill_id
        dest = self.folder / skill_id
        shutil.rmtree(stage, ignore_errors=True)
        shutil.rmtree(old, ignore_errors=True)
        stage.mkdir(parents=True)
        try:
            for p, data in got.items():
                (stage / p).write_bytes(data)
            record = {k: entry[k] for k in ("id", "name", "version", "summary") if k in entry}
            record["files"] = {f["path"]: f["sha256"] for f in files}
            (stage / RECORD).write_text(json.dumps(record, indent=2), encoding="utf-8")
            if dest.exists():
                old.parent.mkdir(parents=True, exist_ok=True)
                move(dest, old)
            move(stage, dest)
        except OSError as e:
            if not dest.exists() and old.exists():
                move(old, dest)  # put the working version back
            raise BadSkill(f"It couldn't be saved on this PC: {e}") from e
        finally:
            shutil.rmtree(stage, ignore_errors=True)
            shutil.rmtree(old, ignore_errors=True)
            for leftover in (self.folder / "_staging", self.folder / "_old"):
                try:
                    leftover.rmdir()
                except OSError:
                    pass
        return record

    def remove(self, skill_id: str, keep_data=False):
        """Remove a skill, and what it kept (settings, to-dos...) unless keep_data: then it's there when it's added again."""
        if not ID.fullmatch(skill_id or ""):
            raise BadSkill("That isn't a skill's name.")
        shutil.rmtree(self.folder / skill_id, ignore_errors=True)
        if not keep_data:
            shutil.rmtree(self.folder / "_data" / skill_id, ignore_errors=True)
