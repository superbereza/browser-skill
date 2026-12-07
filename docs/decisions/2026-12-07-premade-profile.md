# Pre-made profile: agent defaults plus the user's non-personal settings

Date: 2026-12-07 · Status: accepted

## Context

A dedicated profile (see `2026-06-09-dedicated-profile-not-real.md`) starts bare:
English-only languages, a download prompt, password and translate bubbles, a
welcome page. A bare `launch` also opened the config default (`yandex`) while the
logins were in `chrome`, so a session came up signed out.

## Decision

- Before a profile's first start, write `Default/Preferences` with agent defaults and
  an **allow-list** of non-personal settings from the user's own profile of the same
  browser on this machine (`profile.COPY_KEYS`). Nothing outside the list is read —
  no account, sync, cookies, history, passwords, autofill, bookmarks, site
  exceptions, extensions.
- `profile setup` applies the same to an existing profile, keeping its logins; it
  refuses while a live browser holds the profile (`SingletonLock` with a live pid).
- Chrome resets `intl.accept_languages` from the UI locale on every start, so the
  languages are kept in `<profile>/browser-skill.json` and passed as `--accept-lang`.
- `profile reset` starts a profile over: the old directory is renamed to
  `<profile>.old-<time>` (never deleted — it holds logins), a fresh one is set up.
- A bare `launch` opens the browser used last (`~/.browser-skill/state.json`).

## Not done, and why

- **Extensions are not copied.** Their state is MAC-protected per profile in
  `Secure Preferences` (a copied entry is disabled), and most hold an account.
- **`signin.allowed=false` does not stick** — Chrome resets it; not written.
- **Cookies are not carried between machines by copying the folder:** on macOS they
  are encrypted with a Keychain key.

## Verified

Fresh profile on Chrome 158, macOS: after launch and after a restart, downloads,
content settings and disabled prompts persist; `navigator.languages` and the
`Accept-Language` header carry the user's languages.
