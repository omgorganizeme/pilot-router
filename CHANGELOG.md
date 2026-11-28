# Pilot Router versions

## 1.5.0 (2026-11-28)
- New route `POST /conversa` {modelo, corpo}: the Pilot's text and voice conversation (My Day) uses the Gemini key held by
  THIS service, yours. It accepts `ROUTER_TOKEN` or the Pilot's signature (`X-Pilot-Sig`, made with the hash of
  `PILOT_USO_TOKEN`; valid for 5 minutes; the password itself never travels). Without `GEMINI_API_KEY` it answers 409 and
  the Pilot shows "connect your Gemini key in Settings". Calls count in the month's spending and respect your monthly limit.

## 1.4.1 (2026-11-28)
- List prices used for the cost ESTIMATE checked on the official pages on 2026-11-28: Gemini 3.1 Flash-Lite US$ 0.25 (input)
  and US$ 1.50 (output) per 1M tokens; JEV US$ 42 per 1B input tokens. Only the estimated cost and the monthly limit change.

## 1.4.0 (2026-11-28)
- Counts the month's calls and tokens per provider (Gemini, JEV) and sends only the numbers to the Pilot
  (`PILOT_USO_URL`, `PILOT_USO_TOKEN`, both optional).
- Optional monthly limit per provider, set in the Pilot: when reached, the router stops sending tasks to that provider.
- New route `GET /uso` (with `ROUTER_TOKEN`): the month's numbers and estimated cost.

## 1.3.0 (2026-11-28)
- New route `POST /keys/test` {provider: gemini|jev}: the router tests the key it holds and answers only `ok`/`detalhe`
  (never the key; at most one test every 5 s). It is the Pilot's "Test connection" button.
- `TYPESAFE_API_KEY` is optional.

## 1.2.0 (2026-11-28)
- New open route `GET /version`. The Pilot uses it to tell you when a newer version exists.

## 1.1.0
- Claude queue answers: `POST /claude/feito` takes the answer and `GET /claude/respostas` lists them.

## 1.0.0 (2026-11-27)
- First version.

## How to update on your Railway
Router service → Settings → Source: if an update is offered, click Update. If not, Deployments → Redeploy.
