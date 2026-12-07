"""Captcha: deterministic detect (with the widget's state), agent-driven solve.

Per ADR 2026-06-09-captcha: detection is bounded/deterministic and never acts on
its own; the agent chooses what to do. `click` (ADR 2026-12-07-captcha-click) is
the one narrow action: when the agent asks, it ticks an "I'm not a robot"
checkbox with a real mouse click at the checkbox's coordinates (found by its
role inside the widget's frame, not guessed from a screenshot). Every detection
is logged for telemetry (host only, never the full URL).

States, per widget:
  passed     the page already holds the widget's token
  challenge  a task popup (pictures, puzzle) is shown — vision, or a person
  checkbox   a visible "I'm not a robot" checkbox — `captcha click`
  invisible  only the widget's script / badge: it checks on submit, nothing to do
"""
from __future__ import annotations

import json
import random
import time
import urllib.parse

from . import protocol

# type -> markers in a frame URL for: any frame of the widget, its checkbox
# frame, its challenge (task) frame; and the page field that receives the token.
_WIDGETS = {
    "yandex_smartcaptcha": {
        "any": ["smartcaptcha"], "checkbox": ["/checkbox"], "challenge": ["/advanced"],
        "token": "input[name='smart-token']",
    },
    "recaptcha": {
        "any": ["recaptcha"], "checkbox": ["/anchor"], "challenge": ["/bframe"],
        "token": "textarea[name='g-recaptcha-response']",
    },
    "hcaptcha": {
        "any": ["hcaptcha"], "checkbox": ["frame=checkbox"], "challenge": ["frame=challenge"],
        "token": "textarea[name='h-captcha-response']",
    },
    "turnstile": {
        "any": ["turnstile", "challenges.cloudflare.com"],
        "checkbox": ["challenges.cloudflare.com"], "challenge": [],
        "token": "input[name='cf-turnstile-response']",
    },
}
_CHECKBOX = "[role=checkbox], input[type=checkbox], #checkbox"
_ORDER = ["passed", "challenge", "checkbox", "invisible"]  # what to report first


def _visible_box(frame):
    """The frame's box on the page if it is shown at a usable size, else None.
    An invisible captcha keeps its task frame ready but parked off-screen
    (SmartCaptcha: at -10000,-10000), so the box must reach into the viewport."""
    try:
        el = frame.frame_element()
        box = el.bounding_box()
        if not (box and box["width"] >= 30 and box["height"] >= 30 and el.is_visible()):
            return None
        vw, vh = frame.page.evaluate("[innerWidth, innerHeight]")
        if (box["x"] + box["width"] > 0 and box["y"] + box["height"] > 0
                and box["x"] < vw and box["y"] < vh):
            return box
    except Exception:
        pass
    return None


def _token(page, sel: str) -> bool:
    try:
        return bool(page.evaluate(
            "s => [...document.querySelectorAll(s)].some(e => e.value)", sel))
    except Exception:
        return False


def _scan(page) -> list[dict]:
    """Every captcha widget on the page with its state."""
    found = {}
    try:
        frames = page.frames
    except Exception:
        return []
    for frame in frames:
        src = frame.url or ""
        for ctype, w in _WIDGETS.items():
            if not any(k in src for k in w["any"]):
                continue
            item = found.setdefault(ctype, {"type": ctype, "state": "invisible",
                                            "checkbox": None, "challenge": None})
            if any(k in src for k in w["challenge"]) and _visible_box(frame):
                item["challenge"] = frame
            elif any(k in src for k in w["checkbox"]) and _visible_box(frame):
                item["checkbox"] = frame
    for ctype, item in found.items():
        if _token(page, _WIDGETS[ctype]["token"]):
            item["state"] = "passed"
        elif item["challenge"]:
            item["state"] = "challenge"
        elif item["checkbox"]:
            item["state"] = "checkbox"
    return sorted(found.values(), key=lambda i: _ORDER.index(i["state"]))


def _sitekey(page):
    try:
        el = page.query_selector("[data-sitekey]")
        return el.get_attribute("data-sitekey") if el else None
    except Exception:
        return None


def detect(page) -> dict:
    """{present, type, state, sitekey}. Deterministic; logs every hit."""
    info = {"present": False, "type": None, "state": None, "sitekey": None}
    url = ""
    try:
        url = page.url or ""
    except Exception:
        pass
    widgets = _scan(page)
    if widgets:
        info.update(present=True, type=widgets[0]["type"], state=widgets[0]["state"])
    elif "showcaptcha" in url:  # Yandex's own SmartCaptcha page (a redirect)
        info.update(present=True, type="yandex_smartcaptcha", state="checkbox")
    if info["present"]:
        info["sitekey"] = _sitekey(page)
    _log(info, url)
    return info


def needs_attention(page) -> str | None:
    """A one-line note when a captcha wants action (checkbox or task), for the
    replies of navigation and clicks. None when there's nothing to do."""
    try:
        for w in _scan(page):
            if w["state"] == "checkbox":
                return (f"captcha: {w['type']} checkbox shown — "
                        "`browser captcha click` to tick it")
            if w["state"] == "challenge":
                return (f"captcha: {w['type']} task shown — solve it from a "
                        "`screenshot`, or ask the person")
    except Exception:
        pass
    return None


def click(page) -> dict:
    """Tick the visible "I'm not a robot" checkbox like a person: move the mouse
    to its coordinates, click, then wait for the verdict (passed / a task)."""
    widget = next((w for w in _scan(page) if w["state"] == "checkbox"), None)
    if widget is None:
        info = detect(page)
        return {"done": info["state"] == "passed", "state": info["state"],
                "message": "no visible captcha checkbox"
                + (f" (captcha {info['type']} is {info['state']})" if info["present"] else "")}
    frame = widget["checkbox"]
    try:
        box = frame.locator(_CHECKBOX).first.bounding_box(timeout=3000)
    except Exception:
        box = None
    if not box:  # no checkbox element found: aim at the frame's left part
        fb = _visible_box(frame)
        box = {"x": fb["x"] + 12, "y": fb["y"] + fb["height"] / 2 - 12,
               "width": 24, "height": 24}
    x = box["x"] + box["width"] * random.uniform(0.35, 0.65)
    y = box["y"] + box["height"] * random.uniform(0.35, 0.65)
    page.mouse.move(x - random.uniform(80, 160), y + random.uniform(30, 90))
    page.mouse.move(x, y, steps=random.randint(12, 22))
    page.wait_for_timeout(random.randint(150, 400))
    page.mouse.click(x, y, delay=random.randint(50, 120))
    deadline = time.time() + 10
    state = "checkbox"
    while time.time() < deadline:
        page.wait_for_timeout(500)
        now = next((w for w in _scan(page) if w["type"] == widget["type"]), None)
        state = now["state"] if now else "passed"
        if state in ("passed", "challenge"):
            break
    _log({"present": True, "type": widget["type"], "state": f"click->{state}"}, page.url)
    messages = {
        "passed": "passed: the page holds the captcha token",
        "challenge": "a task came up — take a `screenshot` and solve it, or ask the person",
    }
    return {"done": state == "passed", "type": widget["type"], "state": state,
            "at": [round(x), round(y)],
            "message": messages.get(state, f"no verdict yet (state {state}); "
                                    "check again with `captcha status`")}


def _log(info: dict, url: str) -> None:
    if not info.get("present"):
        return
    try:
        protocol.CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        # Only the host: paths and queries carry one-time tokens
        # (e.g. habr's /ident/<token>), and the log is kept forever.
        host = urllib.parse.urlsplit(url).hostname or ""
        with open(protocol.TELEMETRY_FILE, "a") as f:
            f.write(json.dumps({"t": int(time.time()), "host": host, **info}) + "\n")
    except Exception:
        pass


def ask_human(page, message: str | None = None) -> dict:
    """Tier 2.5: surface the captcha to the human in their visible browser."""
    try:
        page.bring_to_front()
    except Exception:
        pass
    return {
        "waiting": True,
        "message": message or
        "Solve the captcha in the visible browser window, then tell me to continue.",
        "hint": "After the human solves it, re-run `captcha status` to confirm it cleared.",
    }


def solve(page, method: str = "auto") -> dict:
    """Tier 1.5/3: library (Cloudflare click) or API solve via playwright-captcha.

    Honest scaffold: requires the optional `playwright-captcha` dependency. Wiring
    per captcha type is added as telemetry justifies it (see the captcha ADR).
    """
    try:
        import playwright_captcha  # noqa: F401
    except Exception:
        return {"error": "playwright-captcha not installed — "
                "`pip install playwright-captcha` for Cloudflare click / 2captcha API; "
                "or `captcha click` for a checkbox, the vision tools "
                "(screenshot / click --at) or `captcha ask-human`"}
    return {"error": "library solve is scaffolded but not yet wired for this captcha type; "
            "use `captcha click`, the vision tools or `captcha ask-human` for now"}
