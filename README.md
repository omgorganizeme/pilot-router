# Pilot Router

A tiny model router you run on **your own** Railway project, with **your own** keys. One Python file, standard library
only, nothing to install.

## What it does
- A simple task (summarise, list, translate, classify, extract, rewrite) is answered by **Gemini**, using your key.
- Who decides whether a task is simple: **JEV** (if you set `TYPESAFE_API_KEY`); without it, a keyword rule.
- A task that needs **Claude** (reasoning, a plan, a decision, code, money, risk) does not call the paid Anthropic API.
  It waits in the `/claude/pendentes` queue, which your own Claude scheduled task (your plan) fetches and solves.
- If Gemini is down, the task goes to the Claude queue instead of being lost.

## Variables (you fill them in on Railway; they stay only there)
| Variable | What for |
|---|---|
| `GEMINI_API_KEY` | your Gemini key (aistudio.google.com/apikey) |
| `TYPESAFE_API_KEY` | your JEV key (optional) |
| `ROUTER_TOKEN` | password for calls to the router (you make it up; use a long text) |
| `GEMINI_MODELO` | Gemini model name (optional; default `gemini-3.1-flash-lite`) |
| `PILOT_USO_URL`, `PILOT_USO_TOKEN` | optional: send the month's call and token COUNTS to your Pilot spending panel (the Pilot gives you both values) |

The Pilot never stores these values. If you paste a key on the Pilot "Your keys" screen, it goes straight to the variable of
this service through the Railway API (with a token you provide, used once); the Pilot keeps only the provider name, the last
4 characters and the result of the last test.

## Routes
- `GET /version` (open): `{"servico":"pilot-router","versao":"1.5.0"}`. The Pilot compares it with the newest version and
  tells you when there is an update.
- `GET /health` (open): `{"servico":"pilot-router","versao":"...","gemini":true|false,"jev":true|false,...}`.
  It only says whether a key is set, never its value.
- `POST /keys/test` (open) with `{"provider": "gemini"}` or `{"provider": "jev"}`: the router tests the key it holds and
  answers only `{"ok": true|false, "detalhe": "..."}`. Never the key; at most one test every 5 seconds. This is the
  "Test connection" button of the Pilot.
- `POST /route` with `Authorization: Bearer <ROUTER_TOKEN>` and `{"task": "...", "ref": "optional"}` returns
  `{"destino":"gemini","resposta":"..."}` or `{"destino":"claude","fila_id":N}`.
- `GET /claude/pendentes` and `POST /claude/feito {"id":N,"answer":"..."}` (same password): your Claude queue. Your own
  Claude scheduled task fetches the pending items, solves each one on your plan and sends the answer back.
  `GET /claude/respostas` lists the answers already delivered.
- `POST /conversa` (JSON body: the Gemini model name plus the generateContent body): one Gemini call (text, speech to text
  or text to speech) with the key this service holds; it is how the Pilot's conversation on My Day talks, at your cost and
  never anyone else's. Accepts the same password or the Pilot's signature header `X-Pilot-Sig` (needs `PILOT_USO_TOKEN`).
- `GET /uso` (same password): the month's numbers per provider (calls, tokens, estimated cost) and your monthly limits.
  Numbers only, never content. When a provider reaches the monthly limit you set in the Pilot, the router stops sending
  tasks to it: the task goes to the Claude queue (or is refused with 429 when you forced that provider).

Field names are in Portuguese because that is the wire format the Pilot reads:

| Field | Meaning |
|---|---|
| `servico`, `versao` | service, version |
| `tarefa` (also accepted as `task`) | task text |
| `destino` | destination: `gemini` or `claude` |
| `resposta` | answer |
| `por`, `motivo` | who decided (`jev`, `rule`, `request`, `fallback`) and why |
| `fila_id`, `pendentes`, `feito`, `respostas` | queue id, pending items, done, answers |
| `uso`, `limites`, `custo_est`, `detalhe` | usage, limits, estimated cost, detail |
| `forcar` | force a destination (`gemini` or `claude`) |
| `erro` | error |

Each decision becomes one JSON line in the service log (route, reason, size). The task text and the keys never go to the log.
The queue lives in the service memory: if the service restarts, pending items must be sent again.

## Deploy
On Railway: New Project → Deploy from GitHub repo → this repository → fill in the variables → Generate Domain.
The healthcheck is `/health`.

Run it on your computer to try it:

```
ROUTER_TOKEN=test PORT=8791 python server.py
curl http://localhost:8791/health
curl -X POST http://localhost:8791/route -H "Authorization: Bearer test" -H "Content-Type: application/json" \
  -d '{"task": "Translate to English: bom dia"}'
```

## Updating
Railway → your router service → Settings → Source: if an update is offered, click Update. If not, Deployments → Redeploy
(the build takes the newest code of this repository). Versions: see [CHANGELOG.md](CHANGELOG.md).

## Cost
Railway and Gemini are billed to your own accounts. The router itself is idle almost all the time.

## License
MIT. See [LICENSE](LICENSE).
