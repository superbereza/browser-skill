"""Browser launch / attach (macOS; Linux headless).

We launch a SEPARATE browser instance on a **dedicated profile** (a non-default
`--user-data-dir`) and attach to it via CDP. This is forced by Chrome/Chromium 136+
security: `--remote-debugging-port` is ignored on the *default* profile (anti
cookie-theft hardening). A dedicated profile is non-default, so the port works — and
we never touch the user's main browser. See ADR 2026-06-09-dedicated-profile-not-real.

The user logs into their accounts once in this profile; sessions then persist, so it
becomes "them" for those sites.
"""
from __future__ import annotations

import os
import shlex
import shutil
import subprocess
import sys
import time
import urllib.request


def _http_ok(port: int) -> bool:
    """True if a debuggable browser is listening on the CDP port."""
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/version", timeout=2) as r:
            return r.status == 200
    except Exception:
        return False


def launch_instance(app: str, port: int, profile_dir: str, restore: bool = False) -> None:
    """Launch a separate instance of `app` on its own profile dir + debug port.

    `open -na` forces a new instance; the distinct `--user-data-dir` keeps it apart
    from the user's running browser (proven to coexist).
    """
    flags = [f"--remote-debugging-port={port}",
             "--remote-allow-origins=*",
             f"--user-data-dir={profile_dir}",
             "--no-first-run", "--no-default-browser-check"]
    if restore:
        flags.append("--restore-last-session")
    from .profile import launch_flags
    flags += launch_flags(profile_dir)
    # Extra browser flags, e.g. a proxy: BROWSER_SKILL_ARGS="--proxy-server=socks5://127.0.0.1:1080".
    flags += shlex.split(os.environ.get("BROWSER_SKILL_ARGS", ""))
    if sys.platform.startswith("linux"):
        # A server has no `open` and usually no display: run the browser's
        # executable directly, headless when there is no display, detached so
        # it outlives the daemon like the macOS instance does.
        if not os.environ.get("DISPLAY") and not os.environ.get("WAYLAND_DISPLAY"):
            flags.append("--headless=new")
        # Ubuntu 23.10+ forbids the user namespaces Chromium's sandbox needs
        # (AppArmor); Playwright launches it without the sandbox too.
        flags.append("--no-sandbox")
        subprocess.Popen([linux_executable(app), *flags, "about:blank"],
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, start_new_session=True)
        return
    args = ["open", "-na", app, "--args", *flags, "about:blank"]
    subprocess.run(args, capture_output=True, text=True, timeout=20)


# Executables of the configured app names on Linux.
_LINUX_NAMES = {
    "Google Chrome": ["google-chrome", "google-chrome-stable"],
    "Chromium": ["chromium", "chromium-browser"],
    "Yandex": ["yandex-browser", "yandex-browser-stable"],
    "Brave Browser": ["brave-browser", "brave"],
    "Microsoft Edge": ["microsoft-edge", "microsoft-edge-stable"],
}


def linux_executable(app: str) -> str:
    """The executable of `app` on Linux: a path as is, a known name found on
    PATH, else Patchright's own Chromium (installed on first use)."""
    if os.path.sep in app and os.access(app, os.X_OK):
        return app
    for name in _LINUX_NAMES.get(app, [app]):
        if found := shutil.which(name):
            return found
    # Asked in a child process: the daemon may already run Patchright's loop.
    path = subprocess.run(
        [sys.executable, "-c", "from patchright.sync_api import sync_playwright\n"
         "with sync_playwright() as p: print(p.chromium.executable_path)"],
        check=True, capture_output=True, text=True, timeout=60).stdout.strip()
    if not os.path.exists(path):
        subprocess.run([sys.executable, "-m", "patchright", "install", "chromium"],
                       check=True, capture_output=True, text=True, timeout=600)
    return path


def ensure_browser(app: str, port: int, profile_dir: str) -> tuple[str, str]:
    """Make `app` attachable on `port` with the dedicated profile. Returns (action, note).

    action ∈ {"attached", "launched"}. Never restarts the user's main browser.
    """
    if _http_ok(port):
        return "attached", f"already debuggable on :{port}"
    launch_instance(app, port, profile_dir)
    for _ in range(60):  # up to 30s
        if _http_ok(port):
            return "launched", f"{app} on :{port} (profile {profile_dir})"
        time.sleep(0.5)
    raise RuntimeError(f"{app} did not expose debug port :{port} within 30s")


def ensure_window(port: int) -> bool:
    """Make sure the browser has at least one page target.

    On macOS a browser whose last window was closed keeps running with no
    window; attaching to it over CDP then fails with "Browser context management
    is not supported". Opening a blank tab through the DevTools HTTP endpoint
    gives it a window again. Returns True if a tab was opened.
    """
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/list", timeout=3) as r:
            import json
            if any(t.get("type") == "page" for t in json.load(r)):
                return False
        req = urllib.request.Request(f"http://127.0.0.1:{port}/json/new?about:blank", method="PUT")
        urllib.request.urlopen(req, timeout=5).close()
        time.sleep(0.5)
        return True
    except Exception:
        return False


def kill_instance(profile_dir: str) -> None:
    """Close only *our* dedicated instance (matched by its profile dir). Precise —
    leaves the user's main browser untouched."""
    subprocess.run(["pkill", "-f", profile_dir], capture_output=True, text=True, timeout=10)
