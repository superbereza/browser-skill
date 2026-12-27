# KDL (kdl.ru)

Lab results in the KDL cabinet (kdl.ru → «Войти»). Russian IP needed.

- Login: phone + date of birth + SMS code (4 digits).
- **The code field is `input[type=number]` — a leading zero is lost** when typed by ref (`0977` →
  «Неверный код»). Focus the field and `browser type --focused <code>`.
- Orders: API `https://kdl.ru/api/next/account/orders/<id>/details` (with the page's cookies,
  e.g. `browser eval` + fetch); PDF via «Скачать PDF». Old orders may answer «у заказа отсутствуют анализы».
