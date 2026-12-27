# apteka.ru

Ordering medicines for pickup on apteka.ru. Works from a foreign server IP, no proxy needed.
Order only after the person said yes to the exact item, price and pharmacy.

## Search and cart

- Search by URL: `https://apteka.ru/search/?q=<urlencoded>`. With one hit it jumps straight to the
  product card; price and «Купить» are in its `innerText`.
- Click «Купить» through the DOM — the first button is the main product, the rest are
  recommendations, and a ref from the search page can land on the wrong one:
  `browser eval '[...document.querySelectorAll("button")].find(b=>/Купить/.test(b.innerText)).click()'`
- Cart `https://apteka.ru/cart/` → «Перейти к оформлению» → `/cart/checkout/`.

## Pickup point

«Выбрать пункт выдачи» → field «Адрес или объект» → type a street → «Найти» → click the
pharmacy's map marker → «Доставить сюда». Markers aren't in the snapshot: click by screenshot
coordinates (`browser click --at x,y`; scale = innerWidth / screenshot width).
Once logged in, the last used pickup point is filled in by itself.

## Login by SMS

Phone into `input[type=tel]` → «Выслать код подтверждения». The code goes into **4 fields
`input[maxlength=1]`**; next to them is an unnamed text field (promo code) that swallows a code
typed by ref. Focus the first `maxlength=1` field and `browser type --focused <code>`, then «Войти».
Use a persistent profile — the login survives, no SMS next time.

## Finish

Check the total, item and pharmacy against what the person approved → «Оформить заказ» →
dialog «Заказ №AD-… успешно оформлен». Leave the bonus «Забрать» popup alone.
Order history: `https://apteka.ru/user/history/`.
