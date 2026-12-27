# Госуслуги — medical records (ЭМД)

Electronic medical documents on gosuslugi.ru. Login is ЕСИА (password + 2FA / passkey) — the
person logs in; a live ЕСИА session then logs into other sites («войти через Госуслуги») by itself.

- Health section: `https://lk.gosuslugi.ru/profile/health` (`gosuslugi.ru/health` is an empty page).
  If the home page shows «Войти» with a live session, click it — it logs in without a prompt.
- **API** (fetch from a gosuslugi.ru tab, cookies go along):
  `GET https://www.gosuslugi.ru/api/documentService/v1/emd/list?categoryId=<1..8>&from=2018-01-01&to=<YYYY-MM-DD>&pageNumber=1&pageSize=100`
  Categories: 1 research protocols, 2 certificates and conclusions, 3 referrals, 4 consultation
  protocols, 5 prescriptions, 6 prevention, 7 hospital discharges, 8 ambulance calls.
  Answer `{listEMD:[{emdrId, organizationName, creationDateTime, docTypeTitle, link}], docCount, lastPage}`.
- The UI shows only the last half year; the API returns everything. Documents issued before
  01.01.2024 aren't available on Госуслуги at all.
- COVID-19 certificates and vaccinations: `https://www.gosuslugi.ru/10602/1`.
