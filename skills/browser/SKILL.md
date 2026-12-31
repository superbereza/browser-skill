---
name: browser
description: Operate a real, headed web browser — navigate, read pages as clickable accessibility snapshots, click, type, fill forms, switch tabs, upload and download files, handle dialogs, and record the network calls a site's frontend makes (to reverse-engineer and automate a web app). Use for any task that needs driving a live browser end to end. A CLI over a persistent Playwright (Patchright) daemon.
---

# browser

Drive a real browser from a coding agent. The agent issues `browser …` commands; a
small auto-managed daemon holds the live browser session, so commands share state
(open tab, the last snapshot's refs) without reconnecting each time.

> **Invoking:** call `browser` directly. It manages its own browser daemon and
> bootstraps its venv on first run (the first call is slower).

## Mental model (read once)

- The **browser** is a separate process holding the dedicated profile and its tabs.
- A **daemon** attaches to it once (Patchright `connect_over_cdp`) and keeps the
  connection; each `browser` command talks to the daemon over a unix socket.
- The agent's **eyes** are `snapshot` — a compact, clickable list of the page; you
  click things by their `[ref=eN]`. This beats screenshots for precision.
- The daemon auto-starts on the first command and **auto-shuts down after 15 min
  idle** (the browser stays open). Nothing to start or stop by hand.

## First: attach

```bash
browser launch            # no name needed: picks one (see below)
browser launch chrome     # pick a browser: yandex | chrome | chromium | brave | edge
browser launch --list     # configured browsers, marks the ones not installed
```

`launch` starts a **separate browser instance on a dedicated profile**
(`~/.browser-skill/profiles/<browser>`) and attaches to it. It runs **alongside** the
user's normal browser and **never touches it** — no restart, nothing closed.

**Two browsers side by side:** each browser gets its own debug port. `launch` only
attaches to a port whose browser runs on *this* profile; if the default port (9222)
belongs to another browser, it finds this profile's instance on a nearby port or starts
it on a free one, and says so (`:9222 belongs to another browser`). Read the `launch`
line before acting: it names the browser, port and the tab it attached to. Switching
with `launch <name>` moves every following command to that browser — when one tab must
not be disturbed (a long transfer, a form half filled), run `browser tabs` before any
`goto`/`reload` and make sure the active tab is the one you mean.

**Dedicated profile, not the default one:** the default profile can't be CDP-attached
(a deliberate browser-security limit), so the skill uses a dedicated one. **First run
it's signed out** — the user signs in once; sessions then persist, so it's
"them" from then on. If a task needs a login the profile doesn't have yet, tell the
user to log in once in that window.

**Bare `launch` picks the browser itself**, in this order: the one used last (if still
installed — logins live in its profile, so it never swaps them for an empty one) →
`default_browser` if set in `~/.browser-skill/config.json` → the first installed of
Chrome, Chromium, Yandex, Brave, Edge → on Linux with none installed, Patchright's
own Chromium (`chromium`). The output names the browser and why, e.g.
`launched: chrome (first installed)`. Give a name only to switch browsers.

**A new profile starts set up, not bare.** On the first `launch` of a profile the
skill writes its settings before the browser opens:

- agent defaults: downloads go to `~/Downloads` without a prompt; no password
  manager, autofill or translate prompts; popups and multiple downloads allowed;
  notifications and geolocation blocked; no welcome page;
- non-personal settings of the user's **own** profile of that browser on this
  machine, by an allow-list only: languages (also sent to sites as
  `Accept-Language`), spellcheck, fonts, zoom, toolbar look, accessibility.
  **Nothing personal is read:** no account, sync, cookies, history, passwords,
  autofill, bookmarks, per-site exceptions or extensions.

Apply the same to an existing profile (its logins stay) — the browser on it must be
closed first:

```bash
browser quit
browser profile setup chrome            # defaults + the user's non-personal settings
browser profile setup chrome --defaults-only
browser profile setup chrome --from "<path to a profile's Default dir>"
```

**Carry one site's sign-in to another machine** (e.g. a Yandex account, which
SmartCaptcha trusts: signed in → no task, fresh profile → a task):

```bash
browser profile export-cookies --site yandex.ru        # → ~/.browser-skill/cookies/<site>-<time>.json, mode 600
browser profile import-cookies --path <file>           # into the attached browser, same-named replaced
```

The file **is the sign-in** — a secret: mode 600, copy it with `scp`, never put it in
git, chat or a screenshot. Export from a dedicated agent account, never the person's
own. A site whose session has no cookies (e.g. the 1C web client keeps it in the open
tab) can't be carried this way — keep that tab open instead.

Start a profile over (signed out, set up as new). The old profile is **moved
aside**, not deleted — the output prints where; move it back to restore its logins.
Ask the user before a reset: it signs them out of every site in that profile.

```bash
browser quit
browser profile reset chrome
```

## The loop

```bash
browser goto https://example.com    # navigate (prints a fresh snapshot)
browser snapshot                    # see the page: lines with [ref=eN]
browser click e12                   # click a ref
browser type e8 "hello world"       # type into a field (real keystrokes)
browser press Enter
```

Actions print a fresh snapshot **by default** so you see the result in one call.
Add `--no-snap` when you don't need it (saves tokens).

## Command reference

| Group | Commands |
|---|---|
| Session | `launch [name] [--port N] [--profile DIR]` · `profile setup\|reset [name] [--from DIR] [--defaults-only]` · `profile export-cookies --site D` · `profile import-cookies --path F` · `stop` (daemon only, browser stays) · `quit` (daemon + browser) · `status` · `tabs` · `tab <idx\|url-substr>` |
| Look | `snapshot` · `text [ref]` (innerText) · `html [ref]` · `screenshot [path] [--full]` |
| Navigate | `goto <url>` · `back` · `forward` · `reload` |
| Act | `click <ref>` · `type <ref> <text…>` `[--instant]` · `type --focused <text…>` (after `click --at`) · `press <key>` · `scroll <down\|up\|ref>` · `hover <ref>` · `select <ref> <value>` |
| Tabs / IO | `new-tab [url]` · `close-tab [idx]` · `upload <ref> <path>` · `download <ref>` |
| Record | `record start [--filter <url-substr>] [--path FILE] [--all]` · `record status` · `record stop` |
| Misc | `wait <sec>` · `wait --for <css>` · `eval <js…>` · `dialog [--policy accept\|dismiss\|human\|default] [--sticky]` |
| Captcha | `captcha status` · `captcha click` · `captcha solve [--method auto\|click\|api]` · `captcha ask-human [--message …]` |

### Targeting ladder (when a ref won't do)

The snapshot is an **AI snapshot**: even icon-only buttons (a `⋮` kebab, a bare ✕) get a
`[ref=eN]`, so **`click <ref>` works for almost everything** — that's the path you want. The
ladder below is the rare fallback when an element genuinely has no ref (dynamic canvas, a
captcha widget, a freshly-injected node before the next snapshot):

```bash
browser click e7                          # 1. by ref (preferred — works even for nameless icons)
browser click --selector "button.More"    # 2. by CSS — clicks directly, NO coords needed
browser click --selector ".cta" --offset 10,10   # 3. selector + pixel offset
browser click --at 640,480                # 4. absolute coordinates (canvas/captcha)
```

If you do need coordinates, getting them is clean — `eval` returns a **string result raw**,
so compute the centre and pipe it straight in (no JSON to unwrap):

```bash
xy=$(browser eval "(()=>{const r=document.querySelector('button.More').getBoundingClientRect();return Math.round(r.x+r.width/2)+','+Math.round(r.y+r.height/2)})()")
browser click --at "$xy"
```

`eval "<js>"` is the universal escape hatch (it can also just `.click()` the element itself).

## Captcha

**You are told when one wants action.** After `goto`, `click`, `reload`, `tab` and
other actions the reply gets a line like
`captcha: yandex_smartcaptcha checkbox shown — browser captcha click to tick it`.
No line → nothing to do (an *invisible* captcha only checks on submit).

`captcha status` → `{present, type, state, sitekey}`; `state` is one of:

| state | means | do |
|---|---|---|
| `invisible` | only the widget's script / "Политика обработки данных" badge | nothing; submit the form as usual |
| `checkbox` | a visible "I'm not a robot" checkbox | `captcha click` |
| `challenge` | a task popup (text from a picture, pictures, puzzle) | solve it from a `screenshot` (below), or ask the person |
| `passed` | the page holds the captcha's token | go on |

The ladder — **your choice**, and ask the person first if they're around:

1. **`captcha click`** ticks the checkbox with a real mouse move and click **at its
   coordinates** (found inside the widget's frame, not guessed), then waits for the
   verdict: `passed`, or `challenge` when a task came up.
2. **A task: solve it from a screenshot, by coordinates.** Refs often fail inside a
   captcha's frame ("element is outside of the viewport"), so:
   ```bash
   browser screenshot                    # read the task; CSS px = image px / devicePixelRatio
   browser click --at 642,675            # into the answer field
   browser type --focused "the words"    # types into the focused field
   browser click --at 716,747            # its Submit
   browser captcha status                # passed?
   ```
   Distorted text is easy to misread; on "Try again" a new task comes — read again,
   or **ask the person what it says** and type their answer.
3. **Ask the person** — `captcha ask-human` brings the window to front (headed only).
4. **Solver** — `captcha solve` (needs the optional `playwright-captcha` dep, and an
   API key in config for the paid path). Off by default.

A coordinate-grid overlay to make tier-2 clicking easier is a deferred idea
(`docs/rfc/2026-06-09-coordinate-grid-overlay.md`) — not built yet.

## Recipes

**Read a page's prose:** `goto <url>` → `text` (whole page) or `text <ref>` (a part).

**Fill + submit a search:**
```bash
browser goto https://example.com
browser snapshot                     # find the input + button refs
browser type e8 "query" && browser press Enter
```

**Skip an interactive flow with a URL formula:** many sites encode the whole search in
the URL — `goto` straight to results instead of clicking through; fewer steps, more
robust.

**Batch over many items (downloads, etc.) — don't shell-loop over JSON.** A `for x in
$(... json ...)` splits a JSON array into one mangled token, and on macroOS a non-interactive
loop can lose `PATH` (so `cp`/`basename` vanish). Two robust options:

```bash
# A) one explicit call per item (each is independent; no array-splitting)
browser download e41
browser download e57

# B) orchestrate in python3 (no word-splitting, full PATH, real error handling)
python3 - <<'PY'
import json, subprocess
ids = json.load(open("/tmp/ids.json"))
for i in ids:
    subprocess.run(["browser", "download", i], check=True)
PY
```

## Recording what the frontend calls

Use when the goal is to **learn a web app's backend API** — "capture how the portal
works so we can automate it", "which endpoints does this page hit", "record my session".

```bash
browser launch chrome
browser record start --filter example.com     # all tabs, incl. ones opened later
browser new-tab https://app.example.com/login # the person signs in and clicks through
browser record status                         # requests so far, file path
browser record stop                           # closes the file, prints top endpoints
```

- Writes JSONL, one object per request: `t`, `type`, `method`, `url`, `status`; for
  XHR/fetch (and any non-GET) also `req_headers`, `post`, `resp_headers`, `body`.
  Top-level navigations come as `{"type":"navigate"}`. Default types are
  xhr/fetch/document/websocket/eventsource; `--all` adds scripts, images, etc.
- Default file: `~/.browser-skill/recordings/rec-<stamp>.jsonl`, mode 600.
- **The file holds live cookies, tokens and personal data.** Keep it out of git and
  out of chat. Publish only derived material (endpoint lists, field names and types).
- The person types passwords and one-time codes themselves; the agent never asks
  for them. Treat the account as read-only unless the person says otherwise.
- While recording, the daemon stays up past its idle timeout; `record stop` (or
  `browser stop`) ends it.
- While recording, native `confirm()`/`alert()` dialogs are left to the person
  (mode `human`): they see the real dialog and answer it. Outside a recording the
  daemon dismisses them unless told otherwise (see Dialogs).
- Request bodies that are not text (file uploads, editor saves) are stored as
  `post_bytes` (length only).
- Typical next step: group by `method + path`, then read bodies to describe each
  endpoint's request and response shape.

## Dialogs and downloads

- **Dialogs.** Every tab is wired. Default: dismiss (`confirm()` → Cancel), except
  during a recording, when the person answers. Before the agent clicks something
  that asks "Are you sure?", run `browser dialog --policy accept` (next dialog only);
  `--sticky` keeps a policy until `browser dialog --policy default`;
  `--policy human` leaves dialogs to the person (agent commands on that tab wait
  until they answer). `browser dialog` shows the last dialog and the current mode.
  Symptom of the default biting: an OK/Cancel box flashes and the action does not happen.
- **Downloads** the person starts in the attached browser are saved to
  `~/Downloads` under their real names (Playwright would otherwise keep them in a
  temp dir under a UUID with no extension). `browser download <ref>` still saves
  where you ask.

## Site guides

Before working with a known site, check [`site-guides/`](site-guides/) — short notes
on the non-obvious bits (URL formulas, async timing, where a `ref` won't click, popups
to dismiss). Currently: `airbnb`, `aviasales`, `chatgpt`, `apteka-ru`, `invitro`, `kdl`, `smartmed` (МЕДСИ), `gosuslugi`.
General catch on Russian sites: SMS codes split into several one-digit fields — focus the first and
`browser type --focused <code>`; numeric code fields drop a leading zero when typed by ref. Add one when you learn
something about a site that the snapshot can't tell you.

## Linux (servers)

`launch` runs the browser's executable directly. Without `DISPLAY`/`WAYLAND_DISPLAY`
it starts headless; it always adds `--no-sandbox` (Ubuntu 23.10+ AppArmor forbids
the user namespaces Chromium's sandbox needs; Playwright does the same).

- **Which browser:** a configured name is looked up on PATH (`chromium`,
  `google-chrome`, …; an absolute path in the config also works). None found →
  Patchright's own Chromium, downloaded on the first `launch` (~300 MB in
  `~/.cache/ms-playwright`).
- **Extra flags:** `BROWSER_SKILL_ARGS="--proxy-server=socks5://127.0.0.1:1080 --lang=ru-RU"`,
  set for the `launch` that starts the browser. To change flags, `browser quit` first.
- **No live window:** look with `snapshot`, `text` and `screenshot` (read the PNG).
- **Looks like a laptop, not a bot:** headless, the skill sets a Full HD laptop
  screen (1920×1080, a 32 px top panel, the window maximized under it) and a normal
  `Chrome/<major>` User-Agent instead of `HeadlessChrome` (major taken from
  `<browser> --version`). Client hints (`Sec-CH-UA`) are already honest. Your own
  `--user-agent` / `--window-size` in `BROWSER_SKILL_ARGS` override these.
- **Still visible to sites:** the data-centre IP, a software GPU (WebGL renderer
  `SwiftShader`), few fonts, UTC time zone. Some sites still answer with a bot page
  or a captcha. A captcha: go down the Captcha ladder (`captcha click`, then a
  task from a `screenshot` — send the person the screenshot and type their answer).
  A bot page (403) with no captcha: tell the person; the Mac is the way there.
- **Network changes abort loads** (`ERR_NETWORK_CHANGED`: a CI box whose containers
  come and go, Wi-Fi). `goto`, `reload` and `new-tab` retry such a load, and reload a
  page whose iframes (a captcha's) came up as error pages; the reply says so. A box
  with many short-lived containers is still a poor home for a browser.
- **The browser died at start?** Its own output is in `$TMPDIR/browser-skill/browser.log`,
  and the `launch` error prints its last lines (missing libraries → install them:
  `<venv>/bin/python -m patchright install-deps chromium`; killed → out of memory:
  Chromium needs ~250 MB plus 100–300 MB per tab).
- **Secrets in snapshots:** a snapshot prints the values of text fields, and a
  password field that is not `type=password` shows the password. Fill secrets from a
  file in a script (`connect_over_cdp` on the debug port) and do not take a snapshot
  of that form afterwards.
- **Stopping:** `browser quit`. Don't `pkill -f <profile path>` from a shell whose
  own command line contains that path: it kills the shell too.

## Notes

- `launch` works on macOS (`open` starts the browser app) and on Linux (see below).
- We attach to a **dedicated-profile instance** we launch — no separate Chromium is
  downloaded, and the user's main browser is never touched. The default profile can't
  be CDP-attached (a browser-security limit), which is why the profile is dedicated and
  signed into once.
- A real, headed, logged-in profile is what makes ordinary use behave like an ordinary
  session; Patchright handles the CDP-level details. See `docs/decisions/`.
- Config: `~/.browser-skill/config.json` (default browser, port, idle minutes,
  browser registry, captcha solver key). Captcha telemetry: `~/.browser-skill/captcha.log` (site host, captcha type and sitekey — never the full URL, which can carry tokens).
