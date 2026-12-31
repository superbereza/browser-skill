"""The persistent daemon (see ADR 2026-06-09-daemon-not-stateless-cli).

Holds one Patchright `connect_over_cdp` session, the current page, and the snapshot
ref-map in memory. Serves newline-delimited JSON over a unix socket, one command at
a time. Auto-shuts down after `idle_minutes` with no command.
"""
from __future__ import annotations

import argparse
import json
import os
import socket
import sys
import time

from . import captcha, driver, profile, protocol, recorder
from . import snapshot as snap

_ACCEPT_POLL = 30  # seconds; also the idle-check granularity
_RECORD_POLL = 0.2  # while recording: how often to pump Playwright events
_IDLE_PUMP = 1.0  # while attached: deliver page events (dialogs, downloads) between commands
DOWNLOADS_DIR = os.path.expanduser("~/Downloads")


def _import_sync_playwright():
    try:
        from patchright.sync_api import sync_playwright  # stealth fork (preferred)
        return sync_playwright
    except Exception:
        from playwright.sync_api import sync_playwright  # fallback
        return sync_playwright


class Daemon:
    def __init__(self, idle_minutes: float):
        self.cfg = protocol.load_config()
        self.idle = idle_minutes * 60
        self.pw = None
        self.browser = None
        self.context = None
        self.page = None
        self.app = None
        self.profile_dir = None
        self.refs: set = set()  # valid ref ids from the most recent AI snapshot
        self.last = time.time()
        self._stop = False
        self._quit_browser = False
        self._dialog = None
        self._dialog_policy = None   # one-shot policy for the next dialog
        self._dialog_sticky = None   # accept | dismiss | human, until changed
        self._dialog_prompt = None
        self._wired: set = set()
        self._downloads: list = []
        self._explicit_download = False
        self.rec: recorder.Recorder | None = None

    # ---- lifecycle ----------------------------------------------------------
    def start(self) -> None:
        self.pw = _import_sync_playwright()().start()
        self._serve()

    def _attach(self, port: int) -> None:
        driver.ensure_window(port)  # a windowless browser refuses CDP attach
        try:
            self.browser = self.pw.chromium.connect_over_cdp(f"http://127.0.0.1:{port}")
        except Exception as e:
            if "context management" not in str(e):
                raise
            driver.ensure_window(port)
            self.browser = self.pw.chromium.connect_over_cdp(f"http://127.0.0.1:{port}")
        self.context = self.browser.contexts[0] if self.browser.contexts else self.browser.new_context()
        self.page = self.context.pages[0] if self.context.pages else self.context.new_page()
        for p in self.context.pages:
            self._wire_dialogs(p)
        self.context.on("page", self._wire_dialogs)

    def _dialog_mode(self) -> str:
        """One-shot policy, else sticky, else: leave dialogs to the person while
        a recording runs (they are driving), dismiss otherwise."""
        return self._dialog_policy or self._dialog_sticky or ("human" if self.rec else "dismiss")

    def _wire_dialogs(self, page) -> None:
        """Wire dialog and download handling on a tab (every tab, once)."""
        if id(page) in self._wired:
            return
        self._wired.add(id(page))

        def handler(dialog):
            mode = self._dialog_mode()
            self._dialog = {"type": dialog.type, "message": dialog.message, "handled": mode}
            try:
                if mode == "accept":
                    dialog.accept(self._dialog_prompt or "")
                elif mode == "dismiss":
                    dialog.dismiss()
                # "human": leave the native dialog open for the person to answer
            except Exception:
                pass
            self._dialog_policy = None  # one-shot
            self._dialog_prompt = None

        def on_download(download):
            if not self._explicit_download:
                self._downloads.append(download)
        try:
            page.on("dialog", handler)
            page.on("download", on_download)
        except Exception:
            pass

    def _save_downloads(self) -> None:
        """Downloads the person starts land in Playwright's temp dir under a UUID
        name; save each to ~/Downloads under its real name."""
        while self._downloads:
            d = self._downloads.pop(0)
            try:
                name = d.suggested_filename or "download"
                dest = os.path.join(DOWNLOADS_DIR, name)
                stem, ext = os.path.splitext(name)
                n = 1
                while os.path.exists(dest):
                    dest = os.path.join(DOWNLOADS_DIR, f"{stem} ({n}){ext}")
                    n += 1
                d.save_as(dest)
            except Exception:
                pass

    def _pump(self) -> None:
        page = self._live_page()
        if page is not None:
            try:
                page.wait_for_timeout(30)
            except Exception:
                pass
        self._save_downloads()

    def _cleanup(self) -> None:
        try:
            if self.rec:
                self.rec.stop(self._live_page())
        except Exception:
            pass
        try:
            if self._quit_browser and self.profile_dir:
                driver.kill_instance(self.profile_dir)  # only our dedicated instance
        except Exception:
            pass
        try:
            if self.pw:
                self.pw.stop()
        except Exception:
            pass

    # ---- serve loop ---------------------------------------------------------
    def _serve(self) -> None:
        protocol.RUNTIME_DIR.mkdir(parents=True, exist_ok=True)
        if protocol.SOCKET_PATH.exists():
            protocol.SOCKET_PATH.unlink()
        srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        srv.bind(str(protocol.SOCKET_PATH))
        srv.listen(8)
        protocol.PID_PATH.write_text(str(os.getpid()))
        try:
            while not self._stop:
                # A recording needs Playwright events pumped between commands and
                # keeps the daemon alive past the idle timeout.
                srv.settimeout(_RECORD_POLL if self.rec else (_IDLE_PUMP if self.context else _ACCEPT_POLL))
                try:
                    conn, _ = srv.accept()
                except socket.timeout:
                    if self.context:
                        self._pump()
                    if self.rec:
                        self.rec.pump(self._live_page())
                        continue
                    if time.time() - self.last > self.idle:
                        break
                    continue
                self._handle(conn)
                self.last = time.time()
        finally:
            self._cleanup()
            srv.close()
            for p in (protocol.SOCKET_PATH, protocol.PID_PATH):
                try:
                    p.unlink()
                except Exception:
                    pass

    def _handle(self, conn) -> None:
        conn.settimeout(180)
        buf = b""
        try:
            while not buf.endswith(b"\n"):
                chunk = conn.recv(65536)
                if not chunk:
                    break
                buf += chunk
            req = json.loads(buf.decode() or "{}")
            resp = self._dispatch(req.get("cmd", ""), req.get("args", {}) or {})
        except Exception as e:
            resp = {"ok": False, "error": f"{type(e).__name__}: {e}"}
        try:
            conn.sendall((json.dumps(resp) + "\n").encode())
        except OSError:
            pass  # the client gave up (timeout, Ctrl-C); keep serving
        finally:
            conn.close()

    # ---- dispatch -----------------------------------------------------------
    def _dispatch(self, cmd: str, a: dict) -> dict:
        if cmd == "ping":
            return {"ok": True, "output": "pong"}
        if cmd == "stop":
            self._stop = True
            return {"ok": True, "output": "daemon stopping (browser left running)"}
        if cmd == "quit":
            self._stop = True
            self._quit_browser = True
            return {"ok": True, "output": "daemon stopping + closing browser"}
        if cmd == "launch":
            return self._cmd_launch(a)
        if cmd == "status":
            return self._cmd_status()
        if cmd == "profile":  # works without a browser: it must be closed anyway
            try:
                return self._cmd_profile(a)
            except Exception as e:
                return {"ok": False, "error": str(e)}

        if self.page is None and self.context is not None:
            # The last tab was closed (by close-tab or by the person): reuse
            # another tab or open one instead of failing every command.
            try:
                pages = self.context.pages
                self.page = pages[0] if pages else self.context.new_page()
                self._wire_dialogs(self.page)
            except Exception:
                self.page = None
        if self.page is None:
            return {"ok": False, "error": "not attached — run `launch` first"}
        handler = getattr(self, f"_cmd_{cmd.replace('-', '_')}", None)
        if handler is None:
            return {"ok": False, "error": f"unknown command: {cmd}"}
        return handler(a)

    def _snap_reply(self, output=None, a=None) -> dict:
        r = {"ok": True}
        if output is not None:
            r["output"] = output
        if not (a or {}).get("no_snap"):
            try:
                text, self.refs = snap.snapshot(self.page)
                r["snapshot"] = text
            except Exception as e:
                r["snapshot_error"] = str(e)
        # Tier 1 of the captcha ADR: flag a captcha that wants action; never act.
        note = captcha.needs_attention(self.page) if self.page is not None else None
        if note:
            r["output"] = f"{r['output']}\n{note}" if r.get("output") else note
        return r

    # ---- commands -----------------------------------------------------------
    def _cmd_launch(self, a: dict) -> dict:
        if a.get("list"):
            return {"ok": True, "output": "\n".join(
                f"{n}{'' if driver.is_installed(b['app']) else '  (not installed)'}"
                for n, b in self.cfg["browsers"].items())}
        try:
            name, why = driver.pick_browser(self.cfg, a.get("name"), protocol.last_browser())
        except RuntimeError as e:
            return {"ok": False, "error": str(e)}
        b = self.cfg["browsers"].get(name)
        if not b:
            return {"ok": False, "error": f"unknown browser '{name}'. "
                    f"configured: {list(self.cfg['browsers'])}"}
        port = int(a.get("port") or self.cfg["port"])
        profile_dir = a.get("profile") or str(protocol.CONFIG_DIR / "profiles" / name)
        notes = []
        # A new profile starts configured, not bare (see profile.py).
        if profile.is_new(profile_dir) and not profile.is_running(profile_dir):
            try:
                notes = profile.setup(profile_dir, b["app"])
            except Exception as e:  # never block a launch on it
                notes = [f"profile setup skipped: {e}"]
        os.makedirs(profile_dir, exist_ok=True)
        self.app = b["app"]
        self.profile_dir = profile_dir
        action, note, port = driver.ensure_browser(self.app, port, profile_dir)
        self._attach(port)
        protocol.remember_browser(name)
        out = f"{action}: {name} ({why}) — {note}; attached {self.page.url}"
        if notes:
            out += "\nnew profile set up: " + "; ".join(notes)
        return self._snap_reply(output=out, a=a)

    def _cmd_profile(self, a: dict) -> dict:
        """`profile setup [name] [--from DIR] [--defaults-only]`: write the agent
        defaults and the user's non-personal settings into a profile (kept
        logins stay). `profile reset [name]`: move the profile aside and start
        a fresh, set-up one. The browser on it must be closed (`browser quit`)."""
        if a.get("sub") in ("export-cookies", "import-cookies"):
            if self.context is None:
                return {"ok": False, "error": "not attached — run `launch` first"}
            if a["sub"] == "export-cookies":
                if not a.get("site"):
                    return {"ok": False, "error": "usage: profile export-cookies --site DOMAIN[,DOMAIN] [--path FILE]"}
                path, names = profile.export_cookies(self.context, a["site"].split(","), a.get("path"))
                return {"ok": True, "output": f"{len(names)} cookies → {path} (mode 600; a secret: "
                        f"never in git or chat)\n" + ", ".join(names)}
            if not a.get("path"):
                return {"ok": False, "error": "usage: profile import-cookies --path FILE"}
            names = profile.import_cookies(self.context, a["path"])
            return {"ok": True, "output": f"{len(names)} cookies imported: " + ", ".join(names)}
        if a.get("sub") not in ("setup", "reset"):
            return {"ok": False, "error": "usage: profile setup|reset [name] [--from DIR] [--defaults-only] | "
                    "profile export-cookies --site D | profile import-cookies --path FILE"}
        name, _ = driver.pick_browser(self.cfg, a.get("name"), protocol.last_browser())
        b = self.cfg["browsers"].get(name)
        if not b:
            return {"ok": False, "error": f"unknown browser '{name}'"}
        profile_dir = a.get("profile") or str(protocol.CONFIG_DIR / "profiles" / name)
        if self.page is not None and self.profile_dir == profile_dir:
            return {"ok": False, "error": "the browser is open on this profile; run `browser quit` first"}
        if a["sub"] == "reset":
            notes = profile.reset(profile_dir, b["app"],
                                  copy_from_user=not a.get("defaults_only"))
        else:
            notes = profile.setup(profile_dir, b["app"], source=a.get("from"),
                                  copy_from_user=not a.get("defaults_only"))
        return {"ok": True, "output": f"{name} ({profile_dir}):\n- " + "\n- ".join(notes)}

    def _cmd_status(self) -> dict:
        if self.page is None:
            return {"ok": True, "output": "not attached"}
        return {"ok": True, "output": json.dumps({"url": self.page.url, "title": self.page.title()})}

    def _cmd_snapshot(self, a: dict) -> dict:
        text, self.refs = snap.snapshot(self.page)
        return {"ok": True, "snapshot": text}

    def _cmd_text(self, a: dict) -> dict:
        if a.get("ref"):
            return {"ok": True, "output": snap.locator_for(self.page, self.refs, a["ref"]).inner_text()}
        return {"ok": True, "output": self.page.inner_text("body")}

    def _cmd_html(self, a: dict) -> dict:
        if a.get("ref"):
            return {"ok": True, "output": snap.locator_for(self.page, self.refs, a["ref"]).inner_html()}
        return {"ok": True, "output": self.page.content()}

    def _cmd_screenshot(self, a: dict) -> dict:
        path = a.get("path") or str(protocol.RUNTIME_DIR / "screenshot.png")
        self.page.screenshot(path=path, full_page=bool(a.get("full")))
        return {"ok": True, "output": path}

    # Chromium aborts loads when the machine's network interfaces change
    # (ERR_NETWORK_CHANGED): Wi-Fi on a laptop, or a CI box whose containers
    # come and go every few seconds. A load is retried; so is a page whose
    # iframes (a captcha's) came up as error pages.
    _NAV_TRIES = 4

    def _load(self, go) -> str:
        note, first = "", go
        for i in range(self._NAV_TRIES):
            try:
                go()
            except Exception as e:
                if "ERR_NETWORK_CHANGED" not in str(e) or i == self._NAV_TRIES - 1:
                    raise
                note = f" (network changed; loaded on try {i + 2})"
                time.sleep(1)
                go = first  # the page may still be the previous one: repeat the load
                continue
            broken = [f for f in self.page.frames[1:] if f.url.startswith("chrome-error://")]
            if not broken or i == self._NAV_TRIES - 1:
                if broken:
                    note += f" ({len(broken)} iframe(s) failed to load)"
                return note
            note = f" ({len(broken)} iframe(s) failed; reloaded, try {i + 2})"
            time.sleep(1)
            go = self.page.reload
        return note

    def _cmd_goto(self, a: dict) -> dict:
        note = self._load(lambda: self.page.goto(a["url"]))
        return self._snap_reply(output=f"at {self.page.url}{note}", a=a)

    def _cmd_back(self, a: dict) -> dict:
        self.page.go_back()
        return self._snap_reply(a=a)

    def _cmd_forward(self, a: dict) -> dict:
        self.page.go_forward()
        return self._snap_reply(a=a)

    def _cmd_reload(self, a: dict) -> dict:
        note = self._load(self.page.reload)
        return self._snap_reply(output=note.strip() or None, a=a)

    def _cmd_click(self, a: dict) -> dict:
        if a.get("at"):
            x, y = a["at"]
            self.page.mouse.click(float(x), float(y))
        elif a.get("selector"):
            loc = self.page.locator(a["selector"])
            if a.get("offset"):
                ox, oy = a["offset"]
                box = loc.bounding_box()
                self.page.mouse.click(box["x"] + float(ox), box["y"] + float(oy))
            else:
                loc.click()
        elif a.get("ref"):
            snap.locator_for(self.page, self.refs, a["ref"]).click()
        else:
            return {"ok": False, "error": "click needs <ref> | --selector <css> | --at x,y"}
        return self._snap_reply(a=a)

    def _cmd_type(self, a: dict) -> dict:
        if a.get("focused"):
            # into whatever has focus (after `click --at`): fields in another
            # site's frame, e.g. a captcha task, that a ref can't reach
            text = " ".join(t for t in (a.get("ref"), a.get("text")) if t)
            self.page.keyboard.type(text, delay=60)
            return self._snap_reply(a=a)
        if a.get("ref"):
            loc = snap.locator_for(self.page, self.refs, a["ref"])
        elif a.get("selector"):
            loc = self.page.locator(a["selector"])
        else:
            return {"ok": False, "error": "type needs <ref> | --selector <css> | --focused"}
        text = a.get("text", "")
        if a.get("instant"):
            loc.fill(text)
        else:
            loc.click()
            loc.press_sequentially(text, delay=30)
        return self._snap_reply(a=a)

    def _cmd_press(self, a: dict) -> dict:
        self.page.keyboard.press(a["key"])
        return self._snap_reply(a=a)

    def _cmd_scroll(self, a: dict) -> dict:
        d = a.get("dir", "down")
        if d in ("down", "up"):
            self.page.mouse.wheel(0, 800 if d == "down" else -800)
        else:  # treat as a ref to scroll into view
            snap.locator_for(self.page, self.refs, d).scroll_into_view_if_needed()
        return self._snap_reply(a=a)

    def _cmd_hover(self, a: dict) -> dict:
        snap.locator_for(self.page, self.refs, a["ref"]).hover()
        return self._snap_reply(a=a)

    def _cmd_select(self, a: dict) -> dict:
        snap.locator_for(self.page, self.refs, a["ref"]).select_option(a["value"])
        return self._snap_reply(a=a)

    def _cmd_tabs(self, a: dict) -> dict:
        lines = []
        for i, p in enumerate(self.context.pages):
            mark = "*" if p is self.page else " "
            try:
                title = p.title()
            except Exception:
                title = ""
            lines.append(f"{mark} {i}  {p.url}  {title!r}")
        return {"ok": True, "output": "\n".join(lines)}

    def _cmd_tab(self, a: dict) -> dict:
        sel = a.get("sel")
        pages = self.context.pages
        target = None
        if sel is not None and str(sel).isdigit() and 0 <= int(sel) < len(pages):
            target = pages[int(sel)]
        elif sel:
            target = next((p for p in pages if sel in p.url), None)
        if target is None:
            return {"ok": False, "error": f"no tab matched '{sel}'"}
        self.page = target
        self._wire_dialogs(self.page)
        self.page.bring_to_front()
        return self._snap_reply(output=f"switched to {self.page.url}", a=a)

    def _cmd_new_tab(self, a: dict) -> dict:
        self.page = self.context.new_page()
        self._wire_dialogs(self.page)
        note = ""
        if a.get("url"):
            note = self._load(lambda: self.page.goto(a["url"]))
        return self._snap_reply(output=note.strip() or None, a=a)

    def _cmd_close_tab(self, a: dict) -> dict:
        pages = self.context.pages
        idx = a.get("idx")
        target = pages[int(idx)] if idx is not None and str(idx).isdigit() else self.page
        target.close()
        self.page = self.context.pages[0] if self.context.pages else None
        if self.page:
            self._wire_dialogs(self.page)
        return self._snap_reply(a=a)

    def _cmd_upload(self, a: dict) -> dict:
        snap.locator_for(self.page, self.refs, a["ref"]).set_input_files(a["path"])
        return self._snap_reply(a=a)

    def _cmd_download(self, a: dict) -> dict:
        self._explicit_download = True
        try:
            with self.page.expect_download() as dl:
                snap.locator_for(self.page, self.refs, a["ref"]).click()
        finally:
            self._explicit_download = False
        d = dl.value
        dest = a.get("path") or str(protocol.RUNTIME_DIR / d.suggested_filename)
        d.save_as(dest)
        return self._snap_reply(output=dest, a=a)

    def _cmd_dialog(self, a: dict) -> dict:
        pol = a.get("policy")
        if pol:
            if pol == "default":
                self._dialog_policy = self._dialog_sticky = None
                return {"ok": True, "output": f"dialogs back to default ({self._dialog_mode()})"}
            if pol not in ("accept", "dismiss", "human"):
                return {"ok": False, "error": "policy: accept | dismiss | human | default"}
            if a.get("sticky"):
                self._dialog_sticky = pol
                self._dialog_prompt = a.get("text")
                return {"ok": True, "output": f"every dialog: {pol} (until `dialog --policy default`)"}
            self._dialog_policy = pol
            self._dialog_prompt = a.get("text")
            return {"ok": True, "output": f"next dialog: {pol}"}
        out = dict(self._dialog or {})
        out["mode"] = self._dialog_mode()
        return {"ok": True, "output": json.dumps(out, ensure_ascii=False)}

    def _cmd_wait(self, a: dict) -> dict:
        if a.get("for"):
            self.page.wait_for_selector(a["for"], timeout=int(float(a.get("timeout", 30))) * 1000)
        else:
            self.page.wait_for_timeout(float(a.get("sec", 1)) * 1000)
        return self._snap_reply(a=a)

    def _cmd_eval(self, a: dict) -> dict:
        # Return a string result RAW (no JSON quoting) so e.g. `return x+','+y`
        # yields `815,176`, pipeable straight into `click --at`. Non-strings
        # (objects/numbers/bool/None) get clean, single-encoded JSON.
        val = self.page.evaluate(a["js"])
        out = val if isinstance(val, str) else json.dumps(val, default=str)
        return {"ok": True, "output": out}

    def _live_page(self):
        pages = self.context.pages if self.context else []
        if self.page in pages:
            return self.page
        return pages[0] if pages else None

    def _cmd_record(self, a: dict) -> dict:
        sub = a.get("sub", "status")
        if sub == "start":
            if self.rec:
                return {"ok": False, "error": f"already recording to {self.rec.path}"}
            self.rec = recorder.Recorder(self.context, a.get("path"), a.get("filter"),
                                         bool(a.get("all")))
            return {"ok": True, "output": json.dumps(self.rec.status(), ensure_ascii=False)}
        if sub == "status":
            if not self.rec:
                return {"ok": True, "output": json.dumps({"recording": False})}
            self.rec.pump(self._live_page())
            return {"ok": True, "output": json.dumps(self.rec.status(), ensure_ascii=False)}
        if sub == "stop":
            if not self.rec:
                return {"ok": False, "error": "not recording"}
            out = self.rec.stop(self._live_page())
            self.rec = None
            return {"ok": True, "output": json.dumps(out, ensure_ascii=False, indent=1)}
        return {"ok": False, "error": f"unknown record subcommand: {sub}"}

    def _cmd_captcha(self, a: dict) -> dict:
        sub = a.get("sub", "status")
        if sub == "status":
            return {"ok": True, "output": json.dumps(captcha.detect(self.page))}
        if sub == "click":
            return {"ok": True, "output": json.dumps(captcha.click(self.page), ensure_ascii=False)}
        if sub == "ask-human":
            return {"ok": True, "output": json.dumps(captcha.ask_human(self.page, a.get("message")))}
        if sub == "solve":
            res = captcha.solve(self.page, a.get("method", "auto"))
            if res.get("error"):
                return {"ok": False, "error": res["error"]}
            return {"ok": True, "output": json.dumps(res)}
        return {"ok": False, "error": f"unknown captcha subcommand: {sub}"}


def main() -> None:
    ap = argparse.ArgumentParser(prog="browser-daemon")
    ap.add_argument("--idle", type=float, default=None, help="idle minutes before auto-shutdown")
    args = ap.parse_args()
    cfg = protocol.load_config()
    idle = args.idle if args.idle is not None else cfg["idle_minutes"]
    Daemon(idle).start()


if __name__ == "__main__":
    main()
