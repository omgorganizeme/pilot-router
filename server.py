"""Pilot model router, cloud version. Runs on YOUR Railway project, with YOUR keys.

Simple tasks go to Gemini (text), optionally classified by JEV, using your own keys. Tasks that need Claude do NOT call the
paid Anthropic API: they wait in the /claude/pendentes queue, which your own Claude scheduled tasks (your plan) fetch and
solve. Python standard library only. No key ever appears in a response or in a log.

Variables, routes and the meaning of the JSON field names (they are the wire format the Pilot expects): see README.md.
"""
import hashlib
import hmac
import json
import os
import re
import sys
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

VERSAO = "1.5.0"
GEMINI_MODELO = os.environ.get("GEMINI_MODELO") or "gemini-3.1-flash-lite"
JEV_URL = "https://api.typesafe.ai/v1/systemone"
JEV_MODELO = "jev-1.14.0"
MAX_TAREFA = 20000
MAX_FILA = 500
MAX_RESPOSTA = 20000
MAX_CONVERSA = 6 * 1024 * 1024  # corpo da conversa: cabe ~2 min de fala em WAV 16 kHz
_MODELO_OK = re.compile(r"^gemini-[a-z0-9.\-]{3,60}$")
# preço de tabela por 1 milhão de tokens (USD) e por chamada; ESTIMATIVA (o Pilot usa a mesma tabela; um teste confere).
# conferido em 28/11/2026 em ai.google.dev/gemini-api/docs/pricing (Gemini 3.1 Flash-Lite, pago) e typesafe.ai (US$ 42 por bilhão de tokens de entrada).
PRECOS = {"gemini": {"in_milhao": 0.25, "out_milhao": 1.50, "chamada": 0.0}, "jev": {"in_milhao": 0.042, "out_milhao": 0.0, "chamada": 0.0}}

# Mesma ideia do roteador do VPS (hq/roteador_modelo.py): o que pede raciocínio, código, decisão ou risco é do Claude.
_CLAUDE = re.compile(
    r"\bcriar\b|desenh|planej|\bpens|analis|an[aá]lise|decid|decis[ãa]o|corrig|revis|diagn[oó]st|estrat[ée]gia|auditoria|"
    r"arquitetura|pesquisa|roteiro|negoci|contrato|program|c[óo]digo|\bbug\b|deploy|seguran[çc]a|dinheiro|pagamento|"
    r"\bplan\b|\bdesign|\bdecide|\bdecision|\banaly[sz]|\breview|\bstrategy|\baudit|\bresearch|\bnegotiat|\bcontract|"
    r"\bcode\b|\bdebug|\bsecurity|\bpayment|\bpricing|\bwrite (a|the) (proposal|plan)", re.I)
_SIMPLES = re.compile(
    r"resum|listar?\b|copiar|traduz|classific|extrai|formata|reescrev|t[íi]tulo|status|lembrete|"
    r"\bsummar|\blist\b|\bcopy\b|\btranslat|\bclassif|\bextract|\bformat|\brewrite|\btitle|\breminder", re.I)

_fila, _feitas, _trava, _seq = [], [], threading.Lock(), [0]
# contagem do mês por provedor (só números) e limites mensais em USD que o cliente define no Pilot.
_uso = {"mes": "", "p": {}}
_limites = {}


def _mes():
    return time.strftime("%Y-%m", time.gmtime())


def custo(prov, c):
    t = PRECOS.get(prov) or {}
    return (c["tokens_in"] * t.get("in_milhao", 0) + c["tokens_out"] * t.get("out_milhao", 0)) / 1e6 + c["chamadas"] * t.get("chamada", 0)


def contar(prov, tin=0, tout=0):
    """Soma 1 chamada ao provedor no mês e avisa o Pilot (só números; nunca texto, chave ou resposta)."""
    with _trava:
        if _uso["mes"] != _mes():
            _uso["mes"], _uso["p"] = _mes(), {}
        c = _uso["p"].setdefault(prov, {"chamadas": 0, "tokens_in": 0, "tokens_out": 0})
        c["chamadas"] += 1
        c["tokens_in"] += int(tin or 0)
        c["tokens_out"] += int(tout or 0)
    threading.Thread(target=enviar_uso, daemon=True).start()


def no_limite(prov):
    """True se o custo estimado do mês já alcançou o limite que o cliente definiu para este provedor."""
    lim = _limites.get(prov)
    with _trava:
        c = _uso["p"].get(prov) if _uso["mes"] == _mes() else None
    return bool(lim) and bool(c) and custo(prov, c) >= float(lim)


def enviar_uso(abrir=urllib.request.urlopen):
    """POST dos números do mês ao Pilot (PILOT_USO_URL + PILOT_USO_TOKEN, ambos opcionais). A resposta traz os limites e o que o
    Pilot já tinha (vale o maior, para o limite não zerar quando este serviço reinicia)."""
    url, tok = os.environ.get("PILOT_USO_URL"), os.environ.get("PILOT_USO_TOKEN")
    if not url or not tok:
        return False
    with _trava:
        corpo = {"mes": _uso["mes"], "provedores": {k: dict(v) for k, v in _uso["p"].items()}}
    try:
        req = urllib.request.Request(url, method="POST", data=json.dumps(corpo).encode(),
                                     headers={"Content-Type": "application/json", "Authorization": "Bearer " + tok})
        with abrir(req, timeout=5) as r:
            d = json.load(r)
    except Exception:
        return False
    with _trava:
        _limites.clear()
        _limites.update({k: float(v) for k, v in (d.get("limites") or {}).items() if v})
        if d.get("mes") == _uso["mes"]:
            for k, v in (d.get("uso") or {}).items():
                c = _uso["p"].setdefault(k, {"chamadas": 0, "tokens_in": 0, "tokens_out": 0})
                for f in c:
                    c[f] = max(c[f], int(v.get(f) or 0))
    return True


def log(**kv):
    """Uma linha JSON por decisão (aparece nos logs do Railway). Só metadado: nunca texto da tarefa nem chave."""
    print(json.dumps({"em": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), **kv}, ensure_ascii=False), flush=True)


def classificar(tarefa, forcar=None, abrir=urllib.request.urlopen):
    """-> (destino 'gemini'|'claude', por, motivo). JEV decide se houver chave; senão a regra por palavras."""
    if forcar in ("gemini", "claude"):
        return forcar, "pedido", "quem chamou escolheu"
    k = os.environ.get("TYPESAFE_API_KEY")
    if k and not no_limite("jev"):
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
                contar("jev", len(tarefa[:4000]) // 4, 0)
                v = str(((json.load(r).get("answers") or {}).get("destino") or {}).get("choice") or "")
        except Exception:
            v = ""
        if v in ("simples", "claude"):
            return ("gemini" if v == "simples" else "claude"), "jev", "JEV classificou como " + v
    if _CLAUDE.search(tarefa):
        return "claude", "regra", "pede raciocínio, decisão, código ou risco"
    if _SIMPLES.search(tarefa) or len(tarefa) < 600:
        return "gemini", "regra", "tarefa de texto simples"
    return "claude", "regra", "tarefa longa sem sinal de ser simples"


_ultimo_teste = {}


def testar_chave(provider, abrir=urllib.request.urlopen):
    """testa a chave que ESTE serviço tem. -> (http, {ok, detalhe}); nunca devolve a chave.
    Rota aberta (o Pilot não tem o ROUTER_TOKEN do cliente): só responde ok/erro e no máximo 1 teste a cada 5 s por provedor."""
    if provider not in ("gemini", "jev"):
        return 400, {"ok": False, "detalhe": "provedor desconhecido"}
    k = os.environ.get("GEMINI_API_KEY" if provider == "gemini" else "TYPESAFE_API_KEY")
    if not k:
        return 200, {"ok": False, "detalhe": "este serviço ainda não tem a chave"}
    with _trava:
        agora = time.time()
        if agora - _ultimo_teste.get(provider, 0) < 5:
            return 429, {"ok": False, "detalhe": "espere alguns segundos"}
        _ultimo_teste[provider] = agora
    try:
        if provider == "gemini":
            req = urllib.request.Request("https://generativelanguage.googleapis.com/v1beta/models?pageSize=1", headers={"x-goog-api-key": k})
        else:
            req = urllib.request.Request(
                JEV_URL, method="POST", headers={"Content-Type": "application/json", "Authorization": "Bearer " + k},
                data=json.dumps({"model": JEV_MODELO, "state": "ping",
                                 "questions": {"ok": {"type": "noul", "instructions": "Is the state the word ping?"}}}).encode())
        with abrir(req, timeout=20) as r:
            return 200, {"ok": r.status == 200, "detalhe": "" if r.status == 200 else "HTTP %s" % r.status}
    except Exception as e:
        return 200, {"ok": False, "detalhe": "HTTP %s" % getattr(e, "code", None) if getattr(e, "code", None) else type(e).__name__}


def gemini(tarefa, abrir=urllib.request.urlopen):
    k = os.environ.get("GEMINI_API_KEY")
    if not k:
        return None, "sem GEMINI_API_KEY neste serviço"
    req = urllib.request.Request(
        f"https://generativelanguage.googleapis.com/v1beta/models/{GEMINI_MODELO}:generateContent", method="POST",
        data=json.dumps({"contents": [{"role": "user", "parts": [{"text": tarefa}]}]}).encode("utf-8"),
        headers={"Content-Type": "application/json", "x-goog-api-key": k})
    try:
        with abrir(req, timeout=60) as r:
            d = json.load(r)
        u = d.get("usageMetadata") or {}
        contar("gemini", u.get("promptTokenCount") or len(tarefa) // 4, u.get("candidatesTokenCount") or 0)
        return "".join(p.get("text", "") for p in d["candidates"][0]["content"]["parts"]).strip() or None, "ok"
    except Exception as e:
        return None, "Gemini não respondeu (%s)" % (getattr(e, "code", None) or type(e).__name__)


def conversa(modelo, corpo, abrir=urllib.request.urlopen):
    """uma chamada generateContent (texto, áudio->texto ou texto->voz) com a chave Gemini deste serviço. -> (http, json).
    Devolve a resposta do Gemini como veio (texto/áudio e contagem de tokens); a chave nunca sai daqui."""
    k = os.environ.get("GEMINI_API_KEY")
    if not k:
        return 409, {"erro": "sem GEMINI_API_KEY neste serviço", "sem_chave": True}
    if not _MODELO_OK.match(str(modelo or "")) or not isinstance(corpo, dict) or not corpo.get("contents"):
        return 400, {"erro": "mande 'modelo' (gemini-...) e 'corpo' (generateContent)"}
    if no_limite("gemini"):
        return 429, {"erro": "limite mensal do Gemini atingido (definido no painel de gasto do Pilot)", "limite": True}
    req = urllib.request.Request(
        f"https://generativelanguage.googleapis.com/v1beta/models/{modelo}:generateContent", method="POST",
        data=json.dumps(corpo).encode("utf-8"), headers={"Content-Type": "application/json", "x-goog-api-key": k})
    try:
        with abrir(req, timeout=90) as r:
            d = json.load(r)
    except Exception as e:
        cod = getattr(e, "code", None)
        return 502, {"erro": "Gemini HTTP %s" % cod if cod else "Gemini sem conexão", "gemini_http": cod,
                     "sem_chave": cod in (401, 403) or None}
    u = d.get("usageMetadata") or {}
    contar("gemini", u.get("promptTokenCount") or 0, u.get("candidatesTokenCount") or 0)
    log(rota="conversa", modelo=modelo, ok=True)
    return 200, d


def assinatura_ok(cabecalho, bruto, agora=None):
    """confere X-Pilot-Sig 't=<unix>,v1=<hmac>' (HMAC-SHA256 de '<t>.' + corpo, com o hash da PILOT_USO_TOKEN; vale 5 min)."""
    tok = os.environ.get("PILOT_USO_TOKEN") or ""
    m = re.match(r"^t=(\d{9,11}),v1=([0-9a-f]{64})$", str(cabecalho or ""))
    if not tok or not m or abs((agora or time.time()) - int(m.group(1))) > 300:
        return False
    segredo = hashlib.sha256(tok.encode()).hexdigest().encode()
    return hmac.compare_digest(hmac.new(segredo, m.group(1).encode() + b"." + bruto, hashlib.sha256).hexdigest(), m.group(2))


def enfileirar(tarefa, ref, motivo):
    with _trava:
        _seq[0] += 1
        item = {"id": _seq[0], "ref": ref, "tarefa": tarefa, "motivo": motivo,
                "em": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
        _fila.append(item)
        del _fila[:-MAX_FILA]
    return item["id"]


def rotear(tarefa, ref=None, forcar=None):
    """Decide e executa. Simples: responde com o Gemini. Claude: marca e deixa na fila do Claude do cliente."""
    destino, por, motivo = classificar(tarefa, forcar)
    if destino == "gemini" and no_limite("gemini"):  # limite mensal do cliente: não manda mais para o Gemini
        if forcar == "gemini":
            log(rota="recusada", por="limite", motivo="limite mensal do Gemini", ref=ref, tam=len(tarefa), ok=False)
            return {"destino": "recusada", "por": "limite", "erro": "limite mensal do Gemini atingido (definido no painel de gasto do Pilot)"}
        destino, por, motivo = "claude", "limite", "limite mensal do Gemini atingido; ficou para o Claude"
    if destino == "gemini":
        texto, det = gemini(tarefa)
        if texto:
            log(rota="gemini", por=por, motivo=motivo, ref=ref, tam=len(tarefa), modelo=GEMINI_MODELO, ok=True)
            return {"destino": "gemini", "por": por, "motivo": motivo, "modelo": GEMINI_MODELO, "resposta": texto}
        motivo = "Gemini indisponível (%s); ficou para o Claude" % det
        por = "queda"
    fid = enfileirar(tarefa, ref, motivo)
    log(rota="claude", por=por, motivo=motivo, ref=ref, tam=len(tarefa), fila_id=fid, ok=True)
    return {"destino": "claude", "por": por, "motivo": motivo, "fila_id": fid,
            "como": "fica em /claude/pendentes até a tarefa agendada do seu Claude buscar (seu plano; nunca API paga)"}


def concluir(fid, resposta=None):
    """A tarefa agendada do Claude do cliente terminou o item: sai dos pendentes e a resposta fica em /claude/respostas."""
    with _trava:
        item = next((i for i in _fila if i["id"] == fid), None)
        if not item:
            return False
        _fila.remove(item)
        _feitas.append({"id": item["id"], "ref": item["ref"], "resposta": str(resposta or "")[:MAX_RESPOSTA],
                        "pedida_em": item["em"], "feita_em": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())})
        del _feitas[:-MAX_FILA]
    return True


class H(BaseHTTPRequestHandler):
    server_version = "pilot-router/" + VERSAO

    def log_message(self, *a):  # o log útil é o de log(); o padrão imprimiria a linha do pedido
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
        if p == "/version":  # aberta, sem segredo; o Pilot compara com a versao mais nova
            return self._json(200, {"servico": "pilot-router", "versao": VERSAO})
        if p in ("", "/health"):
            return self._json(200, {"servico": "pilot-router", "versao": VERSAO, "gemini": bool(os.environ.get("GEMINI_API_KEY")),
                                    "jev": bool(os.environ.get("TYPESAFE_API_KEY")), "token": bool(os.environ.get("ROUTER_TOKEN")),
                                    "claude": "tarefas agendadas do Claude do dono (sem API paga)", "na_fila_do_claude": len(_fila)})
        if not self._auth():
            return self._json(401, {"erro": "ROUTER_TOKEN ausente ou errado"})
        if p == "/claude/pendentes":
            with _trava:
                return self._json(200, {"pendentes": list(_fila)})
        if p == "/uso":  # só números do mês (chamadas, tokens, custo estimado) e os limites; nada de conteúdo
            with _trava:
                u = {k: {**v, "custo_est": round(custo(k, v), 6)} for k, v in _uso["p"].items()}
                return self._json(200, {"mes": _uso["mes"], "estimativa": True, "uso": u, "limites": dict(_limites)})
        if p == "/claude/respostas":
            with _trava:
                return self._json(200, {"respostas": list(_feitas)})
        return self._json(404, {"erro": "rota desconhecida"})

    def do_POST(self):
        p = self.path.split("?")[0].rstrip("/")
        if p == "/keys/test":
            cod, obj = testar_chave(str(self._body().get("provider") or ""))
            log(rota="keys/test", ok=obj.get("ok"))
            return self._json(cod, obj)
        if p == "/conversa":
            n = int(self.headers.get("Content-Length") or 0)
            if not 0 < n <= MAX_CONVERSA:
                return self._json(413, {"erro": "corpo vazio ou grande demais"})
            bruto = self.rfile.read(n)
            if not (self._auth() or assinatura_ok(self.headers.get("X-Pilot-Sig"), bruto)):
                return self._json(401, {"erro": "sem ROUTER_TOKEN nem assinatura do Pilot (PILOT_USO_TOKEN)"})
            try:
                b = json.loads(bruto.decode("utf-8"))
            except ValueError:
                b = {}
            cod, obj = conversa(b.get("modelo"), b.get("corpo")) if isinstance(b, dict) else (400, {"erro": "corpo"})
            return self._json(cod, obj)
        if not self._auth():
            return self._json(401, {"erro": "ROUTER_TOKEN ausente ou errado"})
        b = self._body()
        if p == "/route":
            tarefa = str(b.get("tarefa") or b.get("task") or "").strip()
            if not tarefa or len(tarefa) > MAX_TAREFA:
                return self._json(400, {"erro": "mande 'tarefa' (texto, até %d caracteres)" % MAX_TAREFA})
            r = rotear(tarefa, str(b.get("ref") or "")[:80] or None, b.get("forcar"))
            return self._json(429 if r.get("destino") == "recusada" else 200, r)
        if p == "/claude/feito":
            saiu = concluir(b.get("id"), b.get("resposta") or b.get("answer"))
            log(rota="claude", feito=saiu, fila_id=b.get("id"), tam_resposta=len(str(b.get("resposta") or b.get("answer") or "")))
            return self._json(200, {"ok": saiu})
        return self._json(404, {"erro": "rota desconhecida"})


def main():
    porta = int(os.environ.get("PORT") or 8080)
    log(inicio=True, versao=VERSAO, porta=porta, gemini=bool(os.environ.get("GEMINI_API_KEY")),
        jev=bool(os.environ.get("TYPESAFE_API_KEY")), token=bool(os.environ.get("ROUTER_TOKEN")))
    ThreadingHTTPServer(("0.0.0.0", porta), H).serve_forever()


if __name__ == "__main__":
    sys.exit(main())
