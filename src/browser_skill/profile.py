"""Pre-made profiles: a new profile starts configured for an agent, not bare.

A Chromium profile is a directory; its settings live in `Default/Preferences`
(JSON). Before the browser first opens a profile we write that file with:

1. agent defaults — downloads to ~/Downloads without a prompt, no password
   manager / autofill / translate prompts, popups and
   multiple downloads allowed, notifications blocked, no welcome page;
2. non-personal settings copied from the user's own browser profile on this
   machine, by an explicit allow-list only (languages, spellcheck, search
   engine, fonts, toolbar look). Nothing else is read: no account, sync,
   cookies, history, passwords, autofill, bookmarks, per-site exceptions,
   extensions or their data.

Chrome protects some prefs (startup pages, extensions, homepage) with a
per-profile MAC in `Secure Preferences`; those are deliberately not touched —
a copied value would be reset. Extensions are not copied for that reason and
because most hold an account.
"""
from __future__ import annotations

import json
import os
import pathlib
import sys

# Pref paths copied from the user's profile. Only these, nothing else.
COPY_KEYS = [
    "intl.accept_languages",
    "intl.selected_languages",
    "spellcheck.dictionaries",
    "spellcheck.use_spelling_service",
    "default_search_provider_data.template_url_data",
    "webkit.webprefs.fonts",
    "webkit.webprefs.default_font_size",
    "webkit.webprefs.default_fixed_font_size",
    "webkit.webprefs.minimum_font_size",
    "partition.default_zoom_level",
    "bookmark_bar.show_on_all_tabs",
    "browser.show_home_button",
    "accessibility",
    "settings.a11y",
]

# Where each browser keeps the user's own (default) profile, per platform.
_MAC_USER_DIRS = {
    "Google Chrome": "Google/Chrome",
    "Chromium": "Chromium",
    "Yandex": "Yandex/YandexBrowser",
    "Brave Browser": "BraveSoftware/Brave-Browser",
    "Microsoft Edge": "Microsoft Edge",
}
_LINUX_USER_DIRS = {
    "Google Chrome": "google-chrome",
    "Chromium": "chromium",
    "Yandex": "yandex-browser",
    "Brave Browser": "BraveSoftware/Brave-Browser",
    "Microsoft Edge": "microsoft-edge",
}


def agent_defaults() -> dict:
    downloads = str(pathlib.Path.home() / "Downloads")
    return {
        "download": {"default_directory": downloads, "prompt_for_download": False,
                     "directory_upgrade": True},
        "savefile": {"default_directory": downloads},
        "selectfile": {"last_directory": downloads},
        "credentials_enable_service": False,
        "credentials_enable_autosignin": False,
        "autofill": {"profile_enabled": False, "credit_card_enabled": False},
        "translate": {"enabled": False},
        "browser": {"check_default_browser": False, "has_seen_welcome_page": True},
        "profile": {
            "name": "browser-skill",
            "password_manager_enabled": False,
            "exit_type": "Normal",
            "exited_cleanly": True,
            # 1 allow, 2 block. Popups: sites open payment / OAuth windows.
            "default_content_setting_values": {
                "popups": 1, "automatic_downloads": 1, "notifications": 2,
                "geolocation": 2,
            },
        },
        "intl": {"accept_languages": "ru-RU,ru,en-US,en"},
        "spellcheck": {"dictionaries": ["ru", "en-US"]},
    }


def user_profile_dir(app: str) -> pathlib.Path | None:
    """The user's own default profile of `app` on this machine, if present."""
    home = pathlib.Path.home()
    if sys.platform == "darwin":
        rel = _MAC_USER_DIRS.get(app)
        base = home / "Library/Application Support" / rel if rel else None
    else:
        rel = _LINUX_USER_DIRS.get(app)
        base = home / ".config" / rel if rel else None
    if base and (base / "Default" / "Preferences").exists():
        return base / "Default"
    return None


def _get(d: dict, path: str):
    for part in path.split("."):
        if not isinstance(d, dict) or part not in d:
            return None
        d = d[part]
    return d


def _set(d: dict, path: str, value) -> None:
    parts = path.split(".")
    for part in parts[:-1]:
        d = d.setdefault(part, {})
    d[parts[-1]] = value


def _merge(base: dict, extra: dict) -> None:
    for k, v in extra.items():
        if isinstance(v, dict) and isinstance(base.get(k), dict):
            _merge(base[k], v)
        else:
            base[k] = v


def copied_settings(source: pathlib.Path) -> dict:
    """The allow-listed, non-personal settings of a user profile."""
    prefs = json.loads((source / "Preferences").read_text())
    out: dict = {}
    for key in COPY_KEYS:
        v = _get(prefs, key)
        if v is not None:
            _set(out, key, v)
    return out


SKILL_FILE = "browser-skill.json"


def launch_flags(profile_dir: str) -> list[str]:
    """Browser flags a set-up profile needs at every launch."""
    try:
        conf = json.loads((pathlib.Path(profile_dir) / SKILL_FILE).read_text())
    except Exception:
        return []
    return [f"--accept-lang={conf['accept_lang']}"] if conf.get("accept_lang") else []


def is_running(profile_dir: str) -> bool:
    """A browser holds the profile: it would overwrite our edits on exit."""
    lock = os.path.join(profile_dir, "SingletonLock")
    if not os.path.lexists(lock):
        return False
    try:  # the lock is a symlink "<host>-<pid>"; a killed browser leaves it
        pid = int(os.readlink(lock).rsplit("-", 1)[1])
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except Exception:
        return True


def is_new(profile_dir: str) -> bool:
    return not os.path.exists(os.path.join(profile_dir, "Default", "Preferences"))


def setup(profile_dir: str, app: str, source: str | None = None,
          copy_from_user: bool = True) -> list[str]:
    """Write the agent defaults (and the user's non-personal settings) into
    `profile_dir`. Keeps everything else already there (logins stay).
    Returns human-readable notes. The browser must not be running on it."""
    if is_running(profile_dir):
        raise RuntimeError(f"the browser is running on {profile_dir}; "
                           "run `browser quit` first")
    prefs_path = pathlib.Path(profile_dir) / "Default" / "Preferences"
    prefs_path.parent.mkdir(parents=True, exist_ok=True)
    prefs = json.loads(prefs_path.read_text()) if prefs_path.exists() else {}
    notes = []
    _merge(prefs, agent_defaults())
    notes.append("agent defaults: downloads to ~/Downloads, no password/translate"
                 " prompts, popups allowed, notifications blocked")
    src = pathlib.Path(source).expanduser() if source else (
        user_profile_dir(app) if copy_from_user else None)
    if src and (src / "Preferences").exists():
        copied = copied_settings(src)
        _merge(prefs, copied)
        keys = [k for k in COPY_KEYS if _get(copied, k) is not None]
        notes.append(f"from {src}: " + (", ".join(keys) or "nothing to copy"))
    elif source:
        raise RuntimeError(f"no Preferences in {src}")
    else:
        notes.append("no own profile of this browser found; defaults only")
    # Chrome resets intl.accept_languages from the UI locale on every start;
    # the launch passes it as --accept-lang instead (see launch_flags).
    langs = _get(prefs, "intl.accept_languages")
    if langs:
        (pathlib.Path(profile_dir) / SKILL_FILE).write_text(
            json.dumps({"accept_lang": langs}))
        notes.append(f"languages {langs} (passed as --accept-lang at launch)")
    tmp = prefs_path.with_suffix(".tmp")
    tmp.write_text(json.dumps(prefs))
    os.replace(tmp, prefs_path)
    return notes


def reset(profile_dir: str, app: str, copy_from_user: bool = True) -> list[str]:
    """Start the profile over: the old one is moved aside (its logins are not
    lost — move it back to restore), a fresh one is set up in its place."""
    if is_running(profile_dir):
        raise RuntimeError(f"the browser is running on {profile_dir}; "
                           "run `browser quit` first")
    notes = []
    if os.path.exists(profile_dir):
        import time
        backup = f"{profile_dir.rstrip(os.sep)}.old-{time.strftime('%Y%m%d-%H%M%S')}"
        os.rename(profile_dir, backup)
        notes.append(f"old profile (with its logins) moved to {backup}")
    return notes + setup(profile_dir, app, copy_from_user=copy_from_user)
