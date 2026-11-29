# ADR 2026-11-29: Network recording inside the daemon

**Status:** Accepted

**Context:** A common job is "capture how a web portal talks to its backend so we
can automate it": the person signs in and clicks through, and the agent needs
every XHR/fetch with headers and bodies. The first attempt used a separate
recorder that attached to the same browser over CDP. Both Playwright and
Patchright failed to connect a second client to the skill's running Chrome
(`Browser.setDownloadBehavior: Browser context management is not supported`).
A hand-written raw-CDP recorder worked, but duplicated the connection the daemon
already holds.

**Decision:** Recording is a daemon command, `record start|status|stop`. It adds
context-wide `requestfinished` / `requestfailed` / `page` listeners to the
daemon's existing connection, so every tab, including tabs opened later, is
covered. The Patchright sync API only dispatches events while a call into it is
running, so while a recording is active the accept loop polls every 0.2 s and
pumps Playwright (`page.wait_for_timeout`) between commands. Handlers only queue
requests; bodies are read during the pump. Output is JSONL, mode 600.

**Consequences:**
- No second CDP client, nothing to install; the recording sees exactly the tabs
  the agent drives.
- While recording, the daemon polls and ignores the idle timeout. Recording stops
  with `record stop`, `stop` or `quit`; the file is closed on daemon shutdown.
- A body is read after the request finishes. Long-lived streams (SSE, websockets)
  get a metadata line, not their messages.
- The file holds credentials and personal data; the skill documents keeping it
  out of git and chat.

**Alternatives considered:**
- Separate CDP recorder process — fails to attach with Playwright/Patchright;
  a raw-CDP client works but is a second implementation of the same connection.
- `record_har_path` — only available when Playwright creates the context, not for
  the existing context of an attached browser.
- An async daemon — a larger rewrite for one feature.
