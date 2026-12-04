"""
Mirage's updates: published releases only, installed with a way back.

Where updates come from
- The newest GitHub Release of UPDATE_REPO, never a branch, so work in progress on main never reaches anyone. It's read
  from github.com itself; the API, which only allows 60 requests an hour, is only used with a key (a private repository).
  A release is installed by Mirage only if it carries mirage-update.json (made by release_tool.py in the build),
  which names the app zip, its size and SHA-256: a broken or cut-off download is never installed.

How an update is installed (the installed app only; running from source, you update with git)
1. Download, check the checksum, unpack to <install folder>\\update.
2. Install new packages if requirements.txt changed, then check every part of the new version loads (--selftest).
   If anything fails, nothing in app\\ has changed, and the old packages are installed again.
3. Copy app\\ to app.old, then copy the new files over app\\ and remove code files the new version doesn't have.
   If that fails part way, app.old is copied back (and the old packages).
4. Restart. The new version has one start to reach its window; if it crashes before that, the next start puts
   app.old back by itself, with its packages when they differ (see starting(), confirm() and failed(), called by
   mirage_app.py and ui_web.py). Putting packages back needs the internet; offline, the old version runs with the new ones.
"""

import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

import paths

UPDATE_REPO = "cinwukong/Mirage"   # "owner/name"; config.json "update_repo" can point elsewhere
MANIFEST = "mirage-update.json"
MAX_ZIP = 200 * 1024 * 1024
TOKEN = ""                          # GitHub key from config.json, only needed for a private repository

APP = paths.APP_DIR
STAGE = paths.RUNTIME / "update"
BACKUP = paths.RUNTIME / "app.old"
PENDING = paths.DATA / "update-pending.json"
# never removed or replaced in app\ (older Mirage kept settings and downloads next to its code)
KEEP = {"__pycache__", "config.json", "reminders.json", "mirage.log", "model", "model.zip", "memory", ".webview",
        "speech", "brain", "voices", "voice_model", "voice_cache", "selftest.txt"}
CODE = {".py", ".js", ".css", ".html"}  # code files the new version doesn't have are removed, so none can linger


class UpdateError(Exception):
    pass


def _log(msg):
    try:
        from settings import log
        log(msg)
    except Exception:
        print(msg)


def read_version() -> str:
    try:
        return (APP / "version.txt").read_text(encoding="utf-8").strip() or "0.0.0"
    except Exception:
        return "0.0.0"


def version_tuple(v: str):
    return tuple(int(x) for x in re.findall(r"\d+", str(v))[:3]) or (0,)


def repo(cfg: dict) -> str:
    return (cfg.get("update_repo") or UPDATE_REPO or "").strip().strip("/")


def enabled() -> bool:
    """Updates can be installed from inside Mirage: this is the installed app."""
    return paths.BUNDLED


def why_off() -> str:
    if not paths.BUNDLED:
        return "You run Mirage from source, so update it with git pull instead."
    return ""


# --------------------------------------------------------------------------- #
# GitHub
# --------------------------------------------------------------------------- #
def _get(url: str, accept="application/vnd.github+json", timeout=30, limit=None, on_bytes=None) -> bytes:
    """GET from GitHub. Uses the saved key if there is one; if GitHub rejects it, tries again without it (works
    for public repositories). The key is never sent on to the server a download is redirected to.
    on_bytes(bytes so far): called as the download comes in (for the progress bar)."""
    def fetch(with_key):
        req = urllib.request.Request(url, headers={"User-Agent": "Mirage-updater", "Accept": accept})
        if with_key:
            req.add_unredirected_header("Authorization", f"Bearer {TOKEN}")
        parts, got = [], 0
        with urllib.request.urlopen(req, timeout=timeout) as r:
            while True:
                block = r.read(64 * 1024)
                if not block:
                    break
                parts.append(block)
                got += len(block)
                if limit and got > limit:
                    raise UpdateError("A download was much bigger than it should be, so the update stopped.")
                if on_bytes:
                    on_bytes(got)
        return b"".join(parts)

    if not TOKEN:
        return fetch(False)
    try:
        return fetch(True)
    except urllib.error.HTTPError as e:
        if e.code not in (401, 403, 404):
            raise
        _log(f"GitHub rejected the saved key (HTTP {e.code}); trying without it.")
        return fetch(False)


def latest_release(repo_name: str) -> dict:
    return json.loads(_get(f"https://api.github.com/repos/{repo_name}/releases/latest").decode("utf-8"))


def _asset(release: dict, name: str):
    return next((a for a in release.get("assets") or [] if a.get("name") == name), None)


def _download_asset(asset: dict, limit: int, on_bytes=None) -> bytes:
    """A release file, through the API (works for private repositories with a key, and public ones without)."""
    return _get(asset["url"], accept="application/octet-stream", timeout=120, limit=limit, on_bytes=on_bytes)


def find_update(repo_name: str):
    """(the newest release's manifest, download(limit, on_bytes) -> its app zip). Raises UpdateError, or a network error."""
    if TOKEN:
        rel = latest_release(repo_name)
        man = _asset(rel, MANIFEST)
        if not man:
            raise UpdateError("The newest release has no update files, so download the installer instead.")
        m = read_manifest(_download_asset(man, 64 * 1024))
        if version_tuple(m["version"]) != version_tuple(release_version(rel)):
            raise UpdateError("The release and its manifest name different versions, so it wasn't installed.")
        z = _asset(rel, m["file"])
        if not z:
            raise UpdateError("The release is missing its app file.")
        return m, lambda limit, on_bytes=None: _download_asset(z, limit, on_bytes)
    base = f"https://github.com/{repo_name}/releases/"
    m = read_manifest(_get(base + "latest/download/" + MANIFEST, accept="application/octet-stream", limit=64 * 1024))
    url = f"{base}download/v{m['version']}/{m['file']}"
    return m, lambda limit, on_bytes=None: _get(url, accept="application/octet-stream", timeout=120, limit=limit,
                                                on_bytes=on_bytes)


def explain(e: urllib.error.HTTPError) -> str:
    """What a refusal from GitHub means, in words."""
    if e.code == 404:
        return ("No update was found on GitHub. If the Mirage repository is private, add your GitHub key." if not TOKEN
                else "No update was found, or GitHub refused the key.")
    if e.code in (403, 429):
        when = ""
        try:
            reset, wait = e.headers.get("X-RateLimit-Reset"), e.headers.get("Retry-After")
            at = float(reset) if reset else time.time() + float(wait) if wait else 0
            when = time.strftime("%H:%M", time.localtime(at)) if at else ""
        except (AttributeError, ValueError, OSError):
            pass
        if when or e.code == 429:
            return "GitHub is getting too many requests from your connection. Try again " + (f"after {when}." if when else "later.")
    if e.code in (401, 403):
        return f"GitHub refused the request (error {e.code}). Try again later."
    return f"Couldn't check GitHub (error {e.code})."


def release_version(release: dict) -> str:
    return re.sub(r"^[vV]", "", str(release.get("tag_name") or "")).strip()


# --------------------------------------------------------------------------- #
# What's new (CHANGES.md: "## <version>" headings, each followed by "- " lines)
# --------------------------------------------------------------------------- #
def read_changes(text: str) -> list:
    """[(version, [notes])] in the order CHANGES.md lists them (newest first)."""
    out = []
    for line in (text or "").splitlines():
        line = line.strip()
        m = re.match(r"^##\s+v?(\d+(?:\.\d+)*)\b", line)
        if m:
            out.append((m.group(1), []))
        elif out and line.startswith(("- ", "* ")):
            out[-1][1].append(line[2:].strip())
    return [(v, notes) for v, notes in out if notes]


def whats_new(text: str, seen: str, current: str) -> list:
    """[(version, [notes])], newest first, for the versions after `seen` up to the one you have. Coming from a
    version that didn't keep track (seen is ""), just this version's notes."""
    now = version_tuple(current)
    since = version_tuple(seen) if seen else None
    return [(v, notes) for v, notes in read_changes(text)
            if version_tuple(v) <= now and (version_tuple(v) > since if since else version_tuple(v) == now)]


def changes_file() -> str:
    try:
        return (APP / "CHANGES.md").read_text(encoding="utf-8")
    except OSError:
        return ""


# --------------------------------------------------------------------------- #
# Checking
# --------------------------------------------------------------------------- #
def check(repo_name: str):
    """(latest version or None, newer and installable: bool, what's wrong or "" when all is well)."""
    if not repo_name:
        return None, False, "Updates aren't set up (no GitHub repository)."
    try:
        latest = find_update(repo_name)[0]["version"]
    except urllib.error.HTTPError as e:
        return None, False, explain(e)
    except UpdateError as e:
        return None, False, str(e)
    except Exception as e:
        return None, False, f"Couldn't reach GitHub ({e.__class__.__name__})."
    if version_tuple(latest) <= version_tuple(read_version()):
        return latest, False, ""  # up to date
    if why_off():
        return latest, False, f"Version {latest} is out. " + why_off()
    return latest, True, ""


def read_manifest(data: bytes) -> dict:
    """The manifest as a dict, if it's well formed. Raises UpdateError otherwise."""
    try:
        m = json.loads(data.decode("utf-8"))
        ok = (m.get("name") == "mirage" and re.fullmatch(r"\d+(?:\.\d+){0,3}", str(m.get("version", "")))
              and re.fullmatch(r"[\w.-]+\.zip", str(m.get("file", ""))) and isinstance(m.get("size"), int)
              and 0 < m["size"] <= MAX_ZIP and re.fullmatch(r"[0-9a-f]{64}", str(m.get("sha256", ""))))
    except (ValueError, AttributeError):
        ok = False
    if not ok:
        raise UpdateError("The update's manifest is malformed, so it wasn't installed.")
    return m


# --------------------------------------------------------------------------- #
# Installing
# --------------------------------------------------------------------------- #
def apply(repo_name: str, progress=lambda message, done=None: None) -> list:
    """Download, check and install the newest release. Returns the files that changed. Raises UpdateError
    (or a network error) without having changed anything, except when putting app.old back also failed.
    progress(message, done): done is how far along it is, 0 to 1 (for the progress bar)."""
    if why_off():
        raise UpdateError(why_off())
    progress("Checking the update…", 0.03)
    try:
        m, download = find_update(repo_name)
    except urllib.error.HTTPError as e:
        raise UpdateError(explain(e))
    current = read_version()
    if version_tuple(m["version"]) <= version_tuple(current):
        raise UpdateError("You already have this version, or a newer one.")
    progress("Downloading update…", 0.08)
    size, shown = m["size"], [-1]

    def downloaded(got):  # tell the page at most once per whole percent
        pct = int(100 * min(1.0, got / size))
        if pct != shown[0]:
            shown[0] = pct
            progress(f"Downloading update… {got / 1e6:.1f} of {size / 1e6:.1f} MB", 0.08 + 0.37 * pct / 100)

    blob = download(size, downloaded)
    if len(blob) != m["size"] or hashlib.sha256(blob).hexdigest() != m["sha256"]:
        raise UpdateError("The download doesn't match its checksum, so it wasn't installed.")
    progress("Checking the new version…", 0.5)
    root = unpack(blob)
    try:
        if (root / "version.txt").read_text(encoding="utf-8").strip() != m["version"]:
            raise UpdateError("The update's files don't match its version, so it wasn't installed.")
        old = APP / "requirements.txt"
        before = old.read_bytes() if old.exists() else None
        packages = install_packages(root, progress)
        try:
            progress("Making sure every part of the new version works…", 0.62)
            selftest(root)
            progress("Installing update…", 0.9)
            changed = swap_in(root)
            mark_pending(current, m["version"])
        except Exception:
            if packages and before is not None:  # (not in STAGE: the new version's files are there)
                progress("Putting the old packages back…", 0.95)
                req = STAGE.parent / "requirements-before.txt"
                req.write_bytes(before)
                put_back_packages(req)
                req.unlink(missing_ok=True)
            raise
        progress("Installed.", 0.97)
    finally:
        shutil.rmtree(STAGE, ignore_errors=True)
    _log(f"Updated {current} -> {m['version']}: {', '.join(changed) or 'no file changes'}")
    return changed


def unpack(blob: bytes) -> Path:
    """Unpack the app zip into STAGE, refusing anything that could land outside it. Returns the app folder in it."""
    shutil.rmtree(STAGE, ignore_errors=True)
    STAGE.mkdir(parents=True)
    with zipfile.ZipFile(io.BytesIO(blob)) as zf:
        for info in zf.infolist():
            name = info.filename.replace("\\", "/")
            if name.startswith("/") or ":" in name or ".." in name.split("/") or (info.external_attr >> 16) & 0o170000 == 0o120000:
                raise UpdateError(f"The update contains an unsafe path ({info.filename}), so it wasn't installed.")
        zf.extractall(STAGE)
    if (STAGE / "mirage_app.py").exists():
        return STAGE
    subs = [p for p in STAGE.iterdir() if p.is_dir()]
    if len(subs) == 1 and (subs[0] / "mirage_app.py").exists():
        return subs[0]
    raise UpdateError("The download doesn't look like Mirage, so it wasn't installed.")


def install_packages(root: Path, progress=lambda message, done=None: None) -> bool:
    """Install the packages a new requirements.txt asks for, into Mirage's own Python. True if it changed any."""
    new, old = root / "requirements.txt", APP / "requirements.txt"
    if not new.exists() or (old.exists() and new.read_bytes() == old.read_bytes()):
        return False
    progress("Installing new packages (this can take a few minutes)…", 0.55)
    r = subprocess.run(paths.pip("install", "--disable-pip-version-check", "-r", str(new)), capture_output=True,
                       text=True, creationflags=paths.NO_WINDOW, timeout=1800)
    if r.returncode != 0:
        lines = [line for line in (r.stderr or r.stdout).splitlines() if line.strip()]
        raise UpdateError("The update needs new packages that didn't install, so nothing was changed: "
                          + (lines[-1] if lines else "pip failed")[:200])
    return True


def put_back_packages(req: Path) -> bool:
    """Install the packages of an older requirements.txt again (going back to that version). Offline, the old version
    runs with the newer packages, as before 3.14.0."""
    try:
        r = subprocess.run(paths.pip("install", "--disable-pip-version-check", "--retries", "1", "--timeout", "15", "-r", str(req)),
                           capture_output=True, text=True, creationflags=paths.NO_WINDOW, timeout=1800)
        lines = [line for line in (r.stderr or r.stdout or "").splitlines() if line.strip()]
        why = "" if r.returncode == 0 else (lines[-1] if lines else "pip failed")
    except Exception as e:
        why = str(e) or type(e).__name__
    _log(f"Couldn't put back the old version's packages: {why[:200]}" if why else "Put back the old version's packages.")
    return not why


def selftest(root: Path):
    """Run the new version's own self-check: every part has to load with Mirage's Python."""
    out = paths.DATA / "update-selftest.txt"
    out.unlink(missing_ok=True)
    env = dict(os.environ, MIRAGE_SELFTEST_OUT=str(out))
    try:
        r = subprocess.run([str(paths.python_console()), "-I", "-B", str(root / "mirage_app.py"), "--selftest"],
                           cwd=str(root), env=env, capture_output=True, text=True, timeout=300,
                           creationflags=paths.NO_WINDOW)
        code = r.returncode
    except subprocess.TimeoutExpired:
        code = -1
    if code != 0:
        try:
            first = next((line for line in out.read_text(encoding="utf-8").splitlines() if line.startswith("FAIL")),
                         "no report")
        except OSError:
            first = (r.stderr.strip().splitlines() or ["no report"])[-1] if code != -1 else "it took too long"
        raise UpdateError(f"The new version didn't pass its self-check, so nothing was changed ({first[:160]}).")


def _files(folder: Path) -> set:
    return {p.relative_to(folder) for p in folder.rglob("*")
            if p.is_file() and "__pycache__" not in p.parts and p.relative_to(folder).parts[0] not in KEEP}


def mirror(src: Path, dst: Path) -> list:
    """Make dst's code match src: copy files that differ, remove code files src doesn't have. Returns what changed."""
    changed, want = [], _files(src)
    for rel in sorted(want, key=str):
        data = (src / rel).read_bytes()
        dest = dst / rel
        if dest.exists() and dest.read_bytes() == data:
            continue
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_name(dest.name + ".new")
        tmp.write_bytes(data)
        os.replace(tmp, dest)
        changed.append(str(rel))
    for rel in sorted(_files(dst) - want, key=str):
        if rel.suffix.lower() in CODE:
            (dst / rel).unlink()
            changed.append(f"{rel} (removed)")
    return changed


def swap_in(root: Path) -> list:
    """Keep a copy of the current version in app.old, then put the new files in place; on failure, go back."""
    shutil.rmtree(BACKUP, ignore_errors=True)
    shutil.copytree(APP, BACKUP, ignore=shutil.ignore_patterns("__pycache__", *KEEP))
    try:
        return mirror(root, APP)
    except Exception as e:
        _log(f"Update failed while copying files ({e}); putting the old version back.")
        try:
            mirror(BACKUP, APP)
        except Exception as e2:
            raise UpdateError(f"The update failed and the old version couldn't be fully put back ({e2}). "
                              "Reinstall Mirage from the Releases page.")
        raise UpdateError(f"The update failed while copying files ({e}); the old version is back in place.")


# --------------------------------------------------------------------------- #
# The first start after an update
# --------------------------------------------------------------------------- #
def mark_pending(old: str, new: str):
    paths.DATA.mkdir(parents=True, exist_ok=True)
    PENDING.write_text(json.dumps({"from": old, "to": new, "starts": 0, "at": time.time()}), encoding="utf-8")


def _pending():
    try:
        return json.loads(PENDING.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError):
        PENDING.unlink(missing_ok=True)
        return None


def rollback(why: str) -> bool:
    """Put app.old back. True if it was."""
    info = _pending() or {}
    if not BACKUP.is_dir():
        PENDING.unlink(missing_ok=True)
        return False
    old, new = BACKUP / "requirements.txt", APP / "requirements.txt"
    packages = old.exists() and (not new.exists() or old.read_bytes() != new.read_bytes())
    try:
        mirror(BACKUP, APP)
    except Exception as e:
        _log(f"Couldn't put the old version back after an update: {e}")
        return False
    PENDING.unlink(missing_ok=True)
    if packages:
        put_back_packages(APP / "requirements.txt")
    _log(f"Went back from {info.get('to', 'the update')} to {info.get('from', 'the previous version')}: {why}")
    return True


_this_start = None  # the pending update this process is the first start of (its "at" time)


def starting() -> str:
    """Call first thing at start. Normally "". If the update's first start never reached the window, the old version
    is put back and a message is returned (then restart, so the old code loads)."""
    global _this_start
    info = _pending()
    if not info:
        return ""
    if info.get("starts", 0) >= 1:
        to, back = info.get("to", "the update"), info.get("from", "the previous version")
        if rollback("its first start didn't get going"):
            return f"Mirage {to} didn't start properly, so Mirage went back to {back}."
        return ""
    info["starts"] = info.get("starts", 0) + 1
    _this_start = info.get("at")
    try:
        PENDING.write_text(json.dumps(info), encoding="utf-8")
    except OSError:
        pass
    return ""


def _ours(info) -> bool:
    """The pending update is the one this process started as (not one it has just installed for the next start)."""
    return bool(info) and _this_start is not None and info.get("at") == _this_start


def confirm():
    """The new version is up and running (or quit normally): keep it."""
    if _ours(_pending()):
        PENDING.unlink(missing_ok=True)
        _log("The update started fine.")


def failed(why: str) -> bool:
    """Starting crashed. Right after an update, put the old version back; True if that happened."""
    return _ours(_pending()) and rollback(why[-300:])
