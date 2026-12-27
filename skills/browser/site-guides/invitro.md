# Invitro (lk3.invitro.ru)

Lab results in the Invitro personal cabinet. Geo-blocks foreign IPs — run the browser through a
Russian proxy (`BROWSER_SKILL_ARGS="--proxy-server=socks5://127.0.0.1:<port>"`) or on a machine in Russia.

- Login: phone + SMS code in **6 separate fields**. Click the first, `browser type --focused <code>`.
  A wrong code can't be cleared with `value=""` (React keeps its own state): Backspace ×7, retype.
- Yandex SmartCaptcha on the login form: `browser captcha click`.
- An ad popup intercepts clicks: `browser eval 'document.getElementById("popmechanic-snippet")?.remove()'`.
- Results: «Результаты» → «Скачать» per order → PDF lands in `~/Downloads`
  (request `/site/api/results/pdf?download=true&inz=<ИНЗ>`). The cabinet's «Медкарта» is usually empty.
