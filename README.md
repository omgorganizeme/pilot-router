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

The Pilot never receives these values.

## Routes
- `GET /health` (open): `{"servico":"pilot-router","versao":"1.0.0","gemini":true|false,"jev":true|false,...}`.
  It only says whether a key is set, never its value.
- `POST /route` with `Authorization: Bearer <ROUTER_TOKEN>` and `{"task": "...", "ref": "optional"}` returns
  `{"destino":"gemini","resposta":"..."}` or `{"destino":"claude","fila_id":N}`.
- `GET /claude/pendentes` and `POST /claude/feito {"id":N}` (same password): your Claude queue.

Field names are in Portuguese because that is the wire format the Pilot reads:

| Field | Meaning |
|---|---|
| `servico`, `versao` | service, version |
| `tarefa` (also accepted as `task`) | task text |
| `destino` | destination: `gemini` or `claude` |
| `resposta` | answer |
| `por`, `motivo` | who decided (`jev`, `rule`, `request`, `fallback`) and why |
| `fila_id`, `pendentes`, `feito` | queue id, pending items, done |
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

## Cost
Railway and Gemini are billed to your own accounts. The router itself is idle almost all the time.

## License
MIT. See [LICENSE](LICENSE).
