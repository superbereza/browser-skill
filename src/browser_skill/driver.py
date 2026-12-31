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

from .protocol import RUNTIME_DIR

BROWSER_LOG = RUNTIME_DIR / "browser.log"  # the Linux browser's own output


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
    # Chromium builds cut the language list to one (navigator.languages =
    # ['ru-RU'], Accept-Language "ru-RU,ru;q=0.9"); a person's Chrome sends
    # the whole list, so a cut one sets the agent apart.
    flags.append("--disable-features=" + ",".join(FULL_LANGUAGES))
    # Extra browser flags, e.g. a proxy: BROWSER_SKILL_ARGS="--proxy-server=socks5://127.0.0.1:1080".
    flags += shlex.split(os.environ.get("BROWSER_SKILL_ARGS", ""))
    flags = merge_disable_features(flags)
    if sys.platform.startswith("linux"):
        # A server has no `open` and usually no display: run the browser's
        # executable directly, headless when there is no display, detached so
        # it outlives the daemon like the macOS instance does.
        if not os.environ.get("DISPLAY") and not os.environ.get("WAYLAND_DISPLAY"):
            exe = linux_executable(app)
            # first, so a person's own --user-agent / --window-size from
            # BROWSER_SKILL_ARGS wins (Chromium takes the last of a switch)
            flags[:0] = ["--headless=new", *headless_flags(exe)]
        # Ubuntu 23.10+ forbids the user namespaces Chromium's sandbox needs
        # (AppArmor); Playwright launches it without the sandbox too.
        flags.append("--no-sandbox")
        # Its output goes to a log: a browser that dies at start (missing
        # libraries, out of memory) says why there, see ensure_browser.
        BROWSER_LOG.parent.mkdir(parents=True, exist_ok=True)
        with open(BROWSER_LOG, "w") as log:
            subprocess.Popen([linux_executable(app), *flags, "about:blank"],
                             stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                             start_new_session=True)
        return
    args = ["open", "-na", app, "--args", *flags, "about:blank"]
    subprocess.run(args, capture_output=True, text=True, timeout=20)


FULL_LANGUAGES = ["ReduceAcceptLanguage", "ReduceAcceptLanguageHTTP"]


def merge_disable_features(flags: list[str]) -> list[str]:
    """Chromium honours only one --disable-features: join them all into one,
    in place of the first, so a person's own (BROWSER_SKILL_ARGS) is kept."""
    key = "--disable-features="
    names: list[str] = []
    for f in flags:
        if f.startswith(key):
            names += [n for n in f[len(key):].split(",") if n and n not in names]
    out, done = [], False
    for f in flags:
        if not f.startswith(key):
            out.append(f)
        elif not done:
            out.append(key + ",".join(names))
            done = True
    return out


# A browser without a window looks like a laptop's, not a bot's: the stock
# headless one says "HeadlessChrome" in its User-Agent and has an 800x600
# screen with no taskbar. Client hints (Sec-CH-UA) are already honest.
HEADLESS_SCREEN = (1920, 1080)   # a Full HD laptop
HEADLESS_TOP_BAR = 32            # the desktop's top panel (GNOME)


def headless_flags(exe: str) -> list[str]:
    w, h = HEADLESS_SCREEN
    flags = [f"--window-size={w},{h - HEADLESS_TOP_BAR}",
             f"--screen-info={{{w}x{h} workAreaTop={HEADLESS_TOP_BAR}}}"]
    try:  # "Chromium 140.0.7339.16" / "Google Chrome 140.0.7339.16"
        out = subprocess.run([exe, "--version"], capture_output=True, text=True,
                             timeout=20).stdout
        major = next(t for t in out.split() if t[:1].isdigit()).split(".")[0]
        # Chrome's own reduced form: only the major version is real
        flags.append("--user-agent=Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
                     f"(KHTML, like Gecko) Chrome/{major}.0.0.0 Safari/537.36")
    except Exception:
        pass  # keep the stock User-Agent rather than invent a version
    return flags


# Executables of the configured app names on Linux.
_LINUX_NAMES = {
    "Google Chrome": ["google-chrome", "google-chrome-stable"],
    "Chromium": ["chromium", "chromium-browser"],
    "Yandex": ["yandex-browser", "yandex-browser-stable"],
    "Brave Browser": ["brave-browser", "brave"],
    "Microsoft Edge": ["microsoft-edge", "microsoft-edge-stable"],
}


def is_installed(app: str) -> bool:
    """`app` is on this machine: a macOS .app bundle, or a Linux executable."""
    if os.path.sep in app:
        return os.access(app, os.X_OK)
    if sys.platform == "darwin":
        return any(os.path.isdir(os.path.join(d, f"{app}.app"))
                   for d in ("/Applications", os.path.expanduser("~/Applications")))
    return any(shutil.which(n) for n in _LINUX_NAMES.get(app, [app]))


def pick_browser(cfg: dict, asked: str | None, last: str | None) -> tuple[str, str]:
    """Which configured browser to launch, and why. Asked by name > the one used
    last (if still installed) > `default_browser` set in the config > the first
    installed in the config's order. Linux with none installed: `chromium`
    (Patchright's own Chromium is downloaded for it)."""
    browsers = cfg["browsers"]
    if asked:
        return asked, "asked"
    if last in browsers and is_installed(browsers[last]["app"]):
        return last, "used last"
    if cfg.get("default_browser"):
        return cfg["default_browser"], "config default"
    for name, b in browsers.items():
        if is_installed(b["app"]):
            return name, "first installed"
    if sys.platform.startswith("linux") and "chromium" in browsers:
        return "chromium", "none installed: Patchright's Chromium"
    raise RuntimeError("no browser found: install Google Chrome or Chromium "
                       f"(looked for {[b['app'] for b in browsers.values()]})")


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


def port_owner(port: int) -> str | None:
    """Command line of the process listening on `port`, or None if unknown."""
    try:
        pid = subprocess.run(["lsof", "-nP", f"-iTCP:{port}", "-sTCP:LISTEN", "-t"],
                             capture_output=True, text=True, timeout=5).stdout.split()
        if not pid:
            return None
        return subprocess.run(["ps", "-o", "command=", "-p", pid[0]],
                              capture_output=True, text=True, timeout=5).stdout.strip() or None
    except Exception:
        return None


def _owned_by(cmd: str | None, app: str, profile_dir: str) -> bool | None:
    """Is the browser behind a debug port this `app` on this profile? None if unknown."""
    if cmd is None:
        return None
    return (f"--user-data-dir={profile_dir}" in cmd
            or f"--user-data-dir={os.path.realpath(profile_dir)}" in cmd)


def ensure_browser(app: str, port: int, profile_dir: str) -> tuple[str, str, int]:
    """Make `app` attachable with the dedicated profile. Returns (action, note, port).

    action ∈ {"attached", "launched"}. Never restarts the user's main browser and
    never attaches to a different browser that happens to hold the port: the
    owner's --user-data-dir must be this profile. Otherwise the instance for this
    profile is looked up on nearby ports, or launched on the first free one.
    """
    candidates = [port] + [p for p in range(9222, 9242) if p != port]
    busy = []
    for p in candidates:
        if not _http_ok(p):
            continue
        owned = _owned_by(port_owner(p), app, profile_dir)
        if owned or (owned is None and p == port):
            return "attached", f"already debuggable on :{p}", p
        busy.append(p)
    free = next(p for p in candidates if p not in busy and not _http_ok(p))
    note = f" (:{port} belongs to another browser)" if port in busy else ""
    port = free
    launch_instance(app, port, profile_dir)
    for _ in range(60):  # up to 30s
        if _http_ok(port):
            return "launched", f"{app} on :{port} (profile {profile_dir}){note}", port
        time.sleep(0.5)
    msg = f"{app} did not expose debug port :{port} within 30s"
    try:
        tail = BROWSER_LOG.read_text(errors="replace").strip().splitlines()[-15:]
        if tail:
            msg += f"; its last output ({BROWSER_LOG}):\n" + "\n".join(tail)
    except Exception:
        pass
    raise RuntimeError(msg)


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
