# Captcha: state in detection, `captcha click`, typing into the focused field

Date: 2026-12-07 · Status: accepted · Amends `2026-06-09-captcha-handling.md`

## Context

- Tier 1 promised a flag on each snapshot/navigation; it was never wired —
  detection ran only on `captcha status`.
- Detection said `present` for an invisible SmartCaptcha (1C login page: only the
  badge, the check runs on submit), the same as for a checkbox to tick — misleading.
- On a server (headless, no person at the window) the ladder ended at "ask the
  human", which can't happen there.
- Live on the Yandex SmartCaptcha demo (Chrome 158, macOS): ref clicks inside the
  task frame fail ("element is outside of the viewport"); clicks at coordinates work.
  The person also reported coordinate clicks as the most reliable.

## Decision

- Detection reports a **state** per widget: `invisible` / `checkbox` / `challenge` /
  `passed` (token field filled). Frame URL markers per provider; a frame counts as
  shown when its element is visible and at least 30×30.
- **Tier 1 wired:** action replies append one line when a captcha wants action
  (`checkbox` or `challenge`). Still never acts on its own.
- **`captcha click`** (agent-invoked): ticks the checkbox with a mouse move and
  click at the checkbox's coordinates, found by role inside the widget's frame —
  not hardcoded offsets — and reports the verdict. This is the one narrow handler the
  original ADR deferred; it's justified by the server case and is provider-generic.
- **`type --focused`**: types into the focused element after `click --at`, so a task
  in another site's frame can be answered by coordinates.

## Verified

SmartCaptcha demo, macOS: flag shown after `tab`/`reload`; `captcha click` →
`challenge`; screenshot → `click --at` field → `type --focused` → `click --at`
Submit → `passed`. The agent misread one distorted word ("Try again"); the person's
reading of the next task passed — so for text tasks, sending the person the
screenshot is a sound fallback.
