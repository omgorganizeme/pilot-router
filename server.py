"""Pilot model router, cloud version. Runs on YOUR Railway project, with YOUR keys.

Simple tasks go to Gemini (text), optionally classified by JEV, using your own keys. Tasks that need Claude do NOT call the
paid Anthropic API: they wait in the /claude/pendentes queue, which your own Claude scheduled tasks (your plan) fetch and
solve. Python standard library only. No key ever appears in a response or in a log.

Variables (set on the Railway service): GEMINI_API_KEY, TYPESAFE_API_KEY (JEV, optional), ROUTER_TOKEN (password for calls), PORT.
Routes: GET /health (open, no secret) · POST /route · GET /claude/pendentes · POST /claude/feito (these 3 need Bearer ROUTER_TOKEN).

The JSON field names (servico, versao, tarefa, destino, resposta, motivo, fila_id, pendentes, erro) are the wire format the
Pilot expects, so they stay as they are. See README.md for the English meaning of each one.
"""
import hmac
import json
import os
import re
import sys
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

VERSAO = "1.0.0"
GEMINI_MODELO = os.environ.get("GEMINI_MODELO") or "gemini-3.1-flash-lite"
JEV_URL = "https://api.typesafe.ai/v1/systemone"
JEV_MODELO = "jev-1.14.0"
MAX_TAREFA = 20000
MAX_FILA = 500

# Anything that asks for reasoning, code, a decision or risk belongs to Claude (Portuguese and English keywords).
_CLAUDE = re.compile(
    r"\bcriar\b|desenh|planej|\bpens|analis|an[aá]lise|decid|decis[ãa]o|corrig|revis|diagn[oó]st|estrat[ée]gia|auditoria|"
    r"arquitetura|pesquisa|roteiro|negoci|contrato|program|c[óo]digo|\bbug\b|deploy|seguran[çc]a|dinheiro|pagamento|"
    r"\bplan\b|\bdesign|\bdecide|\bdecision|\banaly[sz]|\breview|\bstrategy|\baudit|\bresearch|\bnegotiat|\bcontract|"
    r"\bcode\b|\bdebug|\bsecurity|\bpayment|\bpricing|\bwrite (a|the) (proposal|plan)", re.I)
_SIMPLES = re.compile(
    r"resum|listar?\b|copiar|traduz|classific|extrai|formata|reescrev|t[íi]tulo|status|lembrete|"
    r"\bsummar|\blist\b|\bcopy\b|\btranslat|\bclassif|\bextract|\bformat|\brewrite|\btitle|\breminder", re.I)

_fila, _trava, _seq = [], threading.Lock(), [0]


def log(**kv):
    """One JSON line per decision (shows up in the Railway logs). Metadata only: never the task text, never a key."""
    print(json.dumps({"em": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), **kv}, ensure_ascii=False), flush=True)


def classificar(tarefa, forcar=None, abrir=urllib.request.urlopen):
    """-> (destination 'gemini'|'claude', decided by, reason). JEV decides if there is a key; otherwise the keyword rule."""
    if forcar in ("gemini", "claude"):
        return forcar, "request", "the caller chose"
    k = os.environ.get("TYPESAFE_API_KEY")
    if k:
        try:
            req = urllib.request.Request(
                JEV_URL, method="POST", headers={"Content-Type": "application/json", "Authorization": "Bearer " + k},
                data=json.dumps({"model": JEV_MODELO, "state": tarefa[:4000], "questions": {"destino": {
                    "type": "choice",
                    "instructions": "Who should do this task? 'simples' = summarise, list, translate, classify, extract, format or "
                                    "rewrite a short text. 'claude' = needs reasoning, planning, a decision, code, research, "
                                    "negotiation or anything involving money or risk.",
                    "criteria": {"simples": "mechanical text task", "claude": "needs judgement or multi-step work"}}}}).encode())
            with abrir(req, timeout=30) as r:
                v = str(((json.load(r).get("answers") or {}).get("destino") or {}).get("choice") or "")
        except Exception:
            v = ""
        if v in ("simples", "claude"):
            return ("gemini" if v == "simples" else "claude"), "jev", "JEV classified it as " + ("simple" if v == "simples" else v)
    if _CLAUDE.search(tarefa):
        return "claude", "rule", "asks for reasoning, a decision, code or risk"
    if _SIMPLES.search(tarefa) or len(tarefa) < 600:
        return "gemini", "rule", "simple text task"
    return "claude", "rule", "long task with no sign of being simple"


def gemini(tarefa, abrir=urllib.request.urlopen):
    k = os.environ.get("GEMINI_API_KEY")
    if not k:
        return None, "no GEMINI_API_KEY on this service"
    req = urllib.request.Request(
        f"https://generativelanguage.googleapis.com/v1beta/models/{GEMINI_MODELO}:generateContent", method="POST",
        data=json.dumps({"contents": [{"role": "user", "parts": [{"text": tarefa}]}]}).encode("utf-8"),
        headers={"Content-Type": "application/json", "x-goog-api-key": k})
    try:
        with abrir(req, timeout=60) as r:
            d = json.load(r)
        return "".join(p.get("text", "") for p in d["candidates"][0]["content"]["parts"]).strip() or None, "ok"
    except Exception as e:
        return None, "Gemini did not answer (%s)" % (getattr(e, "code", None) or type(e).__name__)


def enfileirar(tarefa, ref, motivo):
    with _trava:
        _seq[0] += 1
        item = {"id": _seq[0], "ref": ref, "tarefa": tarefa, "motivo": motivo,
                "em": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
        _fila.append(item)
        del _fila[:-MAX_FILA]
    return item["id"]


def rotear(tarefa, ref=None, forcar=None):
    """Decide and act. Simple: answer with Gemini. Claude: mark it and leave it in your Claude queue."""
    destino, por, motivo = classificar(tarefa, forcar)
    if destino == "gemini":
        texto, det = gemini(tarefa)
        if texto:
            log(rota="gemini", por=por, motivo=motivo, ref=ref, tam=len(tarefa), modelo=GEMINI_MODELO, ok=True)
            return {"destino": "gemini", "por": por, "motivo": motivo, "modelo": GEMINI_MODELO, "resposta": texto}
        motivo = "Gemini unavailable (%s); left for Claude" % det
        por = "fallback"
    fid = enfileirar(tarefa, ref, motivo)
    log(rota="claude", por=por, motivo=motivo, ref=ref, tam=len(tarefa), fila_id=fid, ok=True)
    return {"destino": "claude", "por": por, "motivo": motivo, "fila_id": fid,
            "como": "stays in /claude/pendentes until your Claude scheduled task fetches it (your plan; never the paid API)"}


class H(BaseHTTPRequestHandler):
    server_version = "pilot-router/" + VERSAO

    def log_message(self, *a):  # the useful log is log(); the default one would print the request line
        pass

    def _json(self, code, obj):
        b = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def _auth(self):
        tok = os.environ.get("ROUTER_TOKEN") or ""
        got = (self.headers.get("Authorization") or "")[7:] if (self.headers.get("Authorization") or "").startswith("Bearer ") else ""
        return bool(tok) and hmac.compare_digest(tok.encode(), got.encode())

    def _body(self):
        n = int(self.headers.get("Content-Length") or 0)
        if not 0 < n <= MAX_TAREFA * 4:
            return {}
        try:
            d = json.loads(self.rfile.read(n).decode("utf-8"))
            return d if isinstance(d, dict) else {}
        except ValueError:
            return {}

    def do_GET(self):
        p = self.path.split("?")[0].rstrip("/")
        if p in ("", "/health"):
            return self._json(200, {"servico": "pilot-router", "versao": VERSAO, "gemini": bool(os.environ.get("GEMINI_API_KEY")),
                                    "jev": bool(os.environ.get("TYPESAFE_API_KEY")), "token": bool(os.environ.get("ROUTER_TOKEN")),
                                    "claude": "the owner's Claude scheduled tasks (no paid API)", "na_fila_do_claude": len(_fila)})
        if not self._auth():
            return self._json(401, {"erro": "ROUTER_TOKEN missing or wrong"})
        if p == "/claude/pendentes":
            with _trava:
                return self._json(200, {"pendentes": list(_fila)})
        return self._json(404, {"erro": "unknown route"})

    def do_POST(self):
        p = self.path.split("?")[0].rstrip("/")
        if not self._auth():
            return self._json(401, {"erro": "ROUTER_TOKEN missing or wrong"})
        b = self._body()
        if p == "/route":
            tarefa = str(b.get("tarefa") or b.get("task") or "").strip()
            if not tarefa or len(tarefa) > MAX_TAREFA:
                return self._json(400, {"erro": "send 'task' (text, up to %d characters)" % MAX_TAREFA})
            return self._json(200, rotear(tarefa, str(b.get("ref") or "")[:80] or None, b.get("forcar")))
        if p == "/claude/feito":
            with _trava:
                antes = len(_fila)
                _fila[:] = [i for i in _fila if i["id"] != b.get("id")]
                saiu = antes - len(_fila)
            log(rota="claude", feito=bool(saiu), fila_id=b.get("id"))
            return self._json(200, {"ok": bool(saiu)})
        return self._json(404, {"erro": "unknown route"})


def main():
    porta = int(os.environ.get("PORT") or 8080)
    log(inicio=True, versao=VERSAO, porta=porta, gemini=bool(os.environ.get("GEMINI_API_KEY")),
        jev=bool(os.environ.get("TYPESAFE_API_KEY")), token=bool(os.environ.get("ROUTER_TOKEN")))
    ThreadingHTTPServer(("0.0.0.0", porta), H).serve_forever()


if __name__ == "__main__":
    sys.exit(main())
