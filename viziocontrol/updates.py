import ctypes
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from viziocontrol import PROJECT_URL, REPOSITORY, VERSION
from viziocontrol.profiles import DATA_DIR

ASSET_NAME = "VizioControl.exe"
LATEST_API = f"https://api.github.com/repos/{REPOSITORY}/releases/latest"
UPDATE_DIR = DATA_DIR / "updates"
MAX_BYTES = 150 * 1024 * 1024
VERSION_PATTERN = re.compile(r"v?(\d{1,6})\.(\d{1,6})\.(\d{1,6})", re.ASCII)
ALLOWED_DOWNLOAD_HOSTS = {"github.com", "release-assets.githubusercontent.com", "objects.githubusercontent.com"}


class SafeRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        url = urlsplit(newurl)
        if url.scheme != "https" or url.netloc not in ALLOWED_DOWNLOAD_HOSTS:
            raise OSError("GitHub redirected the download to an unexpected address.")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


@dataclass(frozen=True)
class Release:
    tag: str
    url: str
    size: int
    digest: str


def version(value):
    match = VERSION_PATTERN.fullmatch(value)
    return tuple(map(int, match.groups())) if match else None


def parse_release(data):
    tag = data.get("tag_name", "")
    latest = version(tag)
    if data.get("draft") or data.get("prerelease") or not latest or latest <= version(VERSION):
        return None
    expected = f"{PROJECT_URL}/releases/download/{tag}/{ASSET_NAME}"
    for asset in data.get("assets", []):
        if asset.get("name") != ASSET_NAME or asset.get("state") != "uploaded":
            continue
        size = asset.get("size")
        digest = re.fullmatch(r"sha256:([a-f0-9]{64})", asset.get("digest") or "")
        if asset.get("browser_download_url") == expected and digest and type(size) is int and 0 < size <= MAX_BYTES:
            return Release(tag, expected, size, digest[1])
    raise OSError("GitHub has a newer release without a verifiable Windows download.")


def request(url, accept):
    return Request(url, headers={"User-Agent": f"VizioControl/{VERSION}", "Accept": accept})


def check():
    opener = build_opener(SafeRedirect())
    with opener.open(request(LATEST_API, "application/vnd.github+json"), timeout=12) as response:
        payload = response.read(2 * 1024 * 1024 + 1)
    if len(payload) > 2 * 1024 * 1024:
        raise OSError("GitHub returned an oversized release response.")
    return parse_release(json.loads(payload))


def download(release, destination):
    digest = hashlib.sha256()
    received = 0
    opener = build_opener(SafeRedirect())
    with opener.open(request(release.url, "application/octet-stream"), timeout=20) as response:
        deadline = time.monotonic() + 180
        with destination.open("xb") as file:
            while chunk := response.read(256 * 1024):
                received += len(chunk)
                if received > release.size or time.monotonic() > deadline:
                    raise OSError("The update download exceeded its size or time limit.")
                digest.update(chunk)
                file.write(chunk)
    if received != release.size or digest.hexdigest() != release.digest:
        raise OSError("The update download failed its SHA-256 check.")


def stage(release):
    UPDATE_DIR.mkdir(parents=True, exist_ok=True)
    for old in UPDATE_DIR.glob("pending-*"):
        if old.is_dir() and time.time() - old.stat().st_mtime > 7 * 86400:
            shutil.rmtree(old, ignore_errors=True)
    folder = Path(tempfile.mkdtemp(prefix="pending-", dir=UPDATE_DIR))
    try:
        download(release, folder / ASSET_NAME)
        helper = folder / "Update helper.exe"
        shutil.copyfile(sys.executable, helper)
        return helper
    except Exception:
        shutil.rmtree(folder, ignore_errors=True)
        raise


def fresh_environment():
    return dict(os.environ, PYINSTALLER_RESET_ENVIRONMENT="1")


def start(helper, release):
    subprocess.Popen(
        [str(helper), "--apply-update", sys.executable, release.digest],
        env=fresh_environment(),
    )


def apply_update(target, digest):
    # The running copy lives in the staging directory so Windows can release
    # the original EXE. Put the replacement beside the original for atomic rename.
    source = Path(sys.executable).with_name(ASSET_NAME)
    sibling = None
    try:
        with tempfile.NamedTemporaryFile(prefix=".VizioControl-", suffix=".exe",
                                         dir=target.parent, delete=False) as file:
            sibling = Path(file.name)
            with source.open("rb") as fresh:
                shutil.copyfileobj(fresh, file)
        with sibling.open("rb") as file:
            if hashlib.file_digest(file, "sha256").hexdigest() != digest:
                raise OSError("Update checksum mismatch.")
        subprocess.run([str(sibling), "--verify-install"], check=True, timeout=30,
                       env=fresh_environment(), cwd=target.parent)
        deadline = time.monotonic() + 30
        while True:
            try:
                sibling.replace(target)
                break
            except PermissionError:
                if time.monotonic() >= deadline:
                    raise
                time.sleep(0.25)
        subprocess.Popen([str(target)], cwd=target.parent, env=fresh_environment())
        with suppress(OSError):
            source.unlink(missing_ok=True)
        return 0
    except (OSError, subprocess.SubprocessError):
        ctypes.windll.user32.MessageBoxW(
            None, "The update could not finish. Open VizioControl again or download the release from GitHub.",
            "VizioControl Update", 0x10,
        )
        return 1
    finally:
        with suppress(OSError):
            if sibling:
                sibling.unlink(missing_ok=True)
