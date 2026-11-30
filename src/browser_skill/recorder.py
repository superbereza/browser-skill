"""Network recorder: write what the page's frontend calls to a JSONL file.

Used to learn how a web app talks to its backend so the flow can be automated
(see ADR 2026-11-29-network-recording-in-daemon). Listeners are context-wide, so
every tab — including ones opened later — is covered.

The Patchright sync API only dispatches events while a call into it is running.
Handlers therefore only queue the request; the daemon calls `pump()` between
commands, which lets Playwright deliver events and then reads finished responses.
"""
from __future__ import annotations

import json
import os
import pathlib
import time
from collections import Counter
from urllib.parse import urlsplit

from . import protocol

RECORDINGS_DIR = protocol.CONFIG_DIR / "recordings"
API_TYPES = {"xhr", "fetch"}
DEFAULT_TYPES = API_TYPES | {"document", "websocket", "eventsource"}
MAX_BODY = 4 << 20
# Content types whose bodies are code/assets, not API data.
STATIC_TYPES = ("javascript", "text/css", "font/", "image/", "wasm")


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S%z")


class Recorder:
    def __init__(self, context, path: str | None, url_filter: str | None, all_types: bool):
        self.context = context
        self.filter = url_filter
        self.all_types = all_types
        if path:
            self.path = pathlib.Path(os.path.expanduser(path))
        else:
            self.path = RECORDINGS_DIR / f"rec-{time.strftime('%Y%m%d-%H%M%S')}.jsonl"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        # Recordings carry cookies, tokens and personal data: owner-only.
        fd = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        self.f = os.fdopen(fd, "a", buffering=1)
        self.queue: list = []
        self.count = 0
        self.endpoints: Counter = Counter()
        self.started = time.time()
        self._hooked_pages: set = set()

        context.on("requestfinished", self._on_done)
        context.on("requestfailed", self._on_failed)
        context.on("page", self._hook_page)
        for p in context.pages:
            self._hook_page(p)

    # ---- event handlers (queue only; no Playwright calls here) --------------
    def _wanted(self, req) -> bool:
        if self.filter and self.filter not in req.url:
            return False
        return self.all_types or req.resource_type in DEFAULT_TYPES

    def _on_done(self, req) -> None:
        if self._wanted(req):
            self.queue.append((req, None))

    def _on_failed(self, req) -> None:
        if self._wanted(req):
            self.queue.append((req, req.failure or "failed"))

    def _hook_page(self, page) -> None:
        if id(page) in self._hooked_pages:
            return
        self._hooked_pages.add(id(page))

        def nav(frame):
            if frame.parent_frame is None and (not self.filter or self.filter in frame.url):
                self._write({"t": _now(), "type": "navigate", "url": frame.url})
        page.on("framenavigated", nav)

    # ---- draining -----------------------------------------------------------
    def pump(self, page) -> None:
        """Let Playwright dispatch pending events, then write queued requests."""
        if page is not None:
            try:
                page.wait_for_timeout(30)
            except Exception:
                pass
        self.drain(budget=0.5)

    def drain(self, budget: float | None = None) -> None:
        """Write queued requests; with `budget` (seconds) stop early so the
        daemon's accept loop stays responsive — the rest waits for the next pump."""
        deadline = time.time() + budget if budget else None
        while self.queue:
            if deadline and time.time() > deadline:
                return
            req, failure = self.queue.pop(0)
            try:
                self._write(self._entry(req, failure))
            except Exception as e:
                self._write({"t": _now(), "type": "error", "url": req.url, "error": str(e)})

    def _entry(self, req, failure) -> dict:
        rt = req.resource_type
        e = {"t": _now(), "type": rt, "method": req.method, "url": req.url}
        api = rt in API_TYPES or req.method != "GET"
        if api:
            e["req_headers"] = req.all_headers()
            try:
                if req.post_data:
                    e["post"] = req.post_data
            except UnicodeDecodeError:  # binary body (file upload, editor save)
                buf = req.post_data_buffer
                e["post_bytes"] = len(buf) if buf else 0
        if failure:
            e["error"] = failure
            return e
        r = req.response()
        if r is None:
            return e
        e["status"] = r.status
        if api:
            e["resp_headers"] = r.all_headers()
            ctype = e["resp_headers"].get("content-type", "")
            if any(t in ctype for t in STATIC_TYPES):
                return e  # a bundle or asset fetched by a service worker
            try:
                b = r.body()
                if len(b) <= MAX_BODY:
                    try:
                        e["body"] = b.decode("utf-8")
                    except UnicodeDecodeError:
                        e["body_bytes"] = len(b)
                else:
                    e["body_bytes"] = len(b)
            except Exception as ex:
                e["body_error"] = str(ex)
        return e

    def _write(self, e: dict) -> None:
        if self.f.closed:  # page listeners outlive stop()
            return
        self.f.write(json.dumps(e, ensure_ascii=False) + "\n")
        if e.get("type") in API_TYPES:
            u = urlsplit(e["url"])
            self.endpoints[f"{e['method']} {u.netloc}{u.path}"] += 1
        if e.get("type") != "navigate":
            self.count += 1

    # ---- control ------------------------------------------------------------
    def status(self) -> dict:
        return {"recording": True, "path": str(self.path), "requests": self.count,
                "endpoints": len(self.endpoints), "filter": self.filter,
                "minutes": round((time.time() - self.started) / 60, 1)}

    def stop(self, page) -> dict:
        self.pump(page)
        self.drain()
        for ev, fn in (("requestfinished", self._on_done), ("requestfailed", self._on_failed),
                       ("page", self._hook_page)):
            try:
                self.context.remove_listener(ev, fn)
            except Exception:
                pass
        self.f.close()
        out = self.status()
        out["recording"] = False
        out["top_endpoints"] = [f"{n}× {k}" for k, n in self.endpoints.most_common(15)]
        return out
