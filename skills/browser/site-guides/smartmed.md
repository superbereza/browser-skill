# SmartMed / МЕДСИ (smartmed.pro)

МЕДСИ patient cabinet. Russian IP needed (times out from abroad). The UI is slow to page through;
after login, use its REST API.

## Login

Phone + SMS code in **5 separate fields**: click the first, `browser type --focused <code>`.

## API

1. `browser record start`, open «Медкарта» → «Записи» / «Документы».
2. From the recorded requests take `authorization: Bearer …` (lives ~25 h) and `patientid`.
3. Call `gateway.smartmed.pro` with headers `authorization`, `patientid`, `application-version: 2.2.0`,
   `origin` and `referer` = `https://smartmed.pro` (curl through the same proxy).

| What | Request |
|---|---|
| all visits | `POST /personal/proxyapi/reception-line/v3/receptions/medicalcard/list` body `{"filters":{"types":["offline_reception","online_reception","diagnostic_reception","homecall"],"calendar_states":[],"patients":[<patientid>]},"paginate":{"page":1,"size":50}}` (a `years` filter is ignored) |
| documents | `GET /personal/proxyapi/documents_manager/v1/documents/?page=0&size=50` (pages from 0) |
| file (PDF) | `GET /personal/api/file/storage/v2/<file_id>?patientId=<patientid>` |
| referrals | `GET /personal/proxyapi/referral/v2/referrals?page=1&size=50&sort=date_desc` |
| prescriptions | `POST /personal/proxyapi/connector/web/purpose/?page=1&size=10` body `{"scope":3}` |

- Visit status `done_on_not_progress` («Завершено. Не начиналось») = the visit did not happen.
- Careful: a document page has a «Удалить документ» button.
