# -*- coding: utf-8 -*-
"""Post-it IA - Roteador inteligente de IA (stdlib only, thread-safe).
Gemini (gemini-3.5-flash-lite, pool de chaves) -> OpenRouter (:free) -> Groq -> (chamador cai no local).
Busca opcional: Tavily -> Exa. Chaves lidas de .env do app,
.secrets\\ (gemini_key.txt / *.env), variaveis de ambiente e HKCU\\Environment. NUNCA imprime/loga valores de chave.

Garantias desta versao:
 - orcamento total por chamada (complete(budget=...)): nenhuma pergunta fica minutos presa em timeouts encadeados;
 - erro de rede/timeout pula direto para o proximo provedor (outra chave/modelo do mesmo host nao resolveria);
 - cooldown com backoff exponencial (zera no primeiro sucesso) e estado protegido por lock;
 - _clean() remove qualquer segredo conhecido/parecido antes de um erro chegar a UI, ao status() ou a um log."""
import json
import os
import re
import socket
import threading
import time
import urllib.error
import urllib.request

DIR = os.path.dirname(os.path.abspath(__file__))
_ENV_LINE = re.compile(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=(.*)$")
GEMINI_MODELS = ["gemini-3.5-flash-lite", "gemini-flash-lite-latest", "gemini-3.1-flash-lite"]
OR_PREFERRED = ["google/gemma-4-31b-it:free", "nvidia/nemotron-3.5-lightning:free", "baidu/ernie-5.5-flash-preview:free",
                "google/gemma-4-26b-a4b-it:free", "nvidia/nemotron-3.5-super-vl:free"]
GROQ_MODELS = ["openai/gpt-oss-20b", "qwen/qwen3.8-27b", "openai/gpt-oss-120b"]
LABEL = {"gemini": "Gemini", "openrouter": "OpenRouter", "groq": "Groq", "local": "Local"}
ORDER = {"auto": ["gemini", "openrouter", "groq"], "fast": ["groq", "gemini", "openrouter"], "deep": ["openrouter", "gemini", "groq"]}
# Catalogo de APIs auxiliares (presenca da variavel apenas; nunca expoe valores).
CATALOG = (
    ("firecrawl", "Firecrawl", "FIRECRAWL_API_KEY"),
    ("hunter", "Hunter.io", "HUNTER_API_KEY"),
    ("cloudinary", "Cloudinary", "CLOUDINARY_URL"),
)
_CATALOG_VARS = frozenset(v for _k, _l, v in CATALOG)

ENV_TTL = 60.0            # s de cache do .env/registro
ENV_FILE_MAX = 1 << 20    # ignora "env" gigante (arquivo errado)
MAX_BODY = 2 << 20        # teto de resposta HTTP lida para a RAM (2 MB)
MIN_TRY_S = 2.0           # nao inicia tentativa com menos que isso de orcamento
COOL_MAX = 900.0          # teto do backoff para erros transitorios (15 min)
COOL_AUTH = 3600.0        # chave recusada (401/402/403)
ERR_MAX = 120

_lock = threading.Lock()       # cache do ambiente (_env)
_st_lock = threading.RLock()   # estado dos provedores (_st, _last, _or_cache, _gem_turn)
_env = {"data": {}, "at": 0.0, "secrets": None, "filekey": ""}
_st = {}           # provider -> {"cool": ts, "err": str, "model": str, "ok": ts, "fails": n}
_or_cache = {"models": [], "at": 0.0, "retry": 0.0}
_last = {"provider": "", "model": ""}
_gem_turn = [0]


def _files():
    extra = [p for p in (os.environ.get("POSTIT_ENV_FILES") or "").split(os.pathsep) if p]
    fs = extra + [os.path.join(DIR, ".env")]
    sd = os.path.join(DIR, ".secrets")
    try:
        fs += [os.path.join(sd, f) for f in sorted(os.listdir(sd)) if f.endswith(".env")]
    except OSError:
        pass
    return fs


def _env_value(raw):
    """Valor de uma linha KEY=valor: tira aspas e comentario ' # ...' no fim de valor sem aspas."""
    v = (raw or "").strip()
    if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
        return v[1:-1].strip()
    v = re.split(r"\s+#", v, maxsplit=1)[0]
    return v.strip().strip('"').strip("'")


def _secretish(name):
    n = (name or "").upper()
    return "KEY" in n or "TOKEN" in n or "SECRET" in n or "PASS" in n or name in _CATALOG_VARS


def _wanted_env(name):
    """Variaveis de ambiente/registro que interessam ao roteador (nao copia o ambiente inteiro)."""
    return "KEY" in name or "TOKEN" in name or name in _CATALOG_VARS


def _parse_env_text(text, into=None):
    """Aplica linhas KEY=valor em `into` (o primeiro valor de cada chave vence). Puro/testavel."""
    d = {} if into is None else into
    for ln in text.splitlines():
        if ln.lstrip().startswith("#"):
            continue
        m = _ENV_LINE.match(ln)
        if m:
            v = _env_value(m.group(2))
            if v and m.group(1) not in d:
                d[m.group(1)] = v
    return d


def _load():
    d = {}
    for f in _files():
        try:
            if os.path.getsize(f) > ENV_FILE_MAX:
                continue
            with open(f, encoding="utf-8-sig", errors="replace") as h:
                _parse_env_text(h.read(), d)
        except OSError:
            pass
    for k, v in os.environ.items():
        if v and _wanted_env(k) and k not in d:
            d[k] = v
    if os.name == "nt":
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as k:
                i = 0
                while True:
                    try:
                        n, v, _t = winreg.EnumValue(k, i)
                    except OSError:
                        break
                    i += 1
                    if isinstance(v, str) and v and n not in d and _wanted_env(n):
                        d[n] = v
        except Exception:
            pass
    return d


def env():
    """Dicionario (somente leitura) das variaveis conhecidas. Recarrega a cada ENV_TTL s."""
    with _lock:
        if time.time() - _env["at"] > ENV_TTL:
            _env["data"], _env["at"], _env["secrets"] = _load(), time.time(), None
        return _env["data"]


def reload():
    with _lock:
        _env["at"] = 0.0
        _env["secrets"] = None


def gemini_keys():
    e, out = env(), []
    try:
        with open(os.path.join(DIR, ".secrets", "gemini_key.txt"), encoding="utf-8-sig") as h:
            fk = h.read(4096).strip()
        out.append(fk)
        if fk != _env["filekey"]:
            with _lock:
                _env["filekey"], _env["secrets"] = fk, None
    except OSError:
        pass
    out += [e.get("GEMINI_API_KEY")] + [e.get("GEMINI_API_KEY_%d" % i) for i in range(2, 10)] + \
        [e.get("GEMINI_KEY_%d" % i) for i in range(5)] + [e.get("GOOGLE_API_KEY")]
    seen, res = set(), []
    for k in out:
        if k and k not in seen:
            seen.add(k); res.append(k)
    return res


def _has(p):
    if p == "gemini":
        return bool(gemini_keys())
    var = {"openrouter": "OPENROUTER_API_KEY", "groq": "GROQ_API_KEY", "tavily": "TAVILY_API_KEY", "exa": "EXA_API_KEY"}.get(p)
    return bool(var and str(env().get(var) or "").strip())


def _s(p):
    with _st_lock:
        return _st.setdefault(p, {"cool": 0.0, "err": "", "model": "", "ok": 0.0, "fails": 0})


# ------------------------------------------------------------------ higiene de segredos
_SECRET_RE = re.compile(r"(AIza[0-9A-Za-z_-]{20,}|sk-[0-9A-Za-z_-]{10,}|gsk_[0-9A-Za-z]{10,}|tvly-[0-9A-Za-z_-]{8,})")
_BEARER_RE = re.compile(r"(?i)\b(bearer|basic)\s+[A-Za-z0-9._~+/=-]{6,}")
_KV_RE = re.compile(r"(?i)\b((?:x-goog-|x-)?(?:api[_-]?)?key|token|secret|password|senha|authorization)(\s*[=:]\s*)([^\s&\"',;]+)")
_USERINFO_RE = re.compile(r"://[^/\s:@]+:[^/\s@]+@")
_LONG_RE = re.compile(r"(?<![A-Za-z0-9_-])[A-Za-z0-9_-]{32,}(?![A-Za-z0-9_-])")


def _known_secrets():
    """Valores reais carregados (para mascarar por igualdade). Nunca sai deste modulo."""
    with _lock:
        sec = _env["secrets"]
        if sec is None:
            vals = {v for k, v in _env["data"].items() if isinstance(v, str) and len(v) >= 8 and _secretish(k)}
            if len(_env["filekey"]) >= 8:
                vals.add(_env["filekey"])
            for v in list(vals):      # URL com credenciais (cloudinary://chave:segredo@nuvem): mascara as partes tambem
                m = re.search(r"://([^/\s:@]+):([^/\s@]+)@", v)
                if m:
                    vals.update(p for p in m.groups() if len(p) >= 8)
            sec = _env["secrets"] = tuple(sorted(vals, key=len, reverse=True))
        return sec


def _clean(msg, limit=ERR_MAX):
    """Texto de erro seguro para UI/log: mascara chaves conhecidas e qualquer coisa com cara de segredo."""
    s = str(msg)
    for v in _known_secrets():
        if v in s:
            s = s.replace(v, "***")
    s = _SECRET_RE.sub("***", s)
    s = _BEARER_RE.sub(lambda m: m.group(1) + " ***", s)
    s = _KV_RE.sub(lambda m: m.group(1) + m.group(2) + "***", s)
    s = _USERINFO_RE.sub("://***@", s)
    s = _LONG_RE.sub("***", s)
    return s[:limit]


# ------------------------------------------------------------------ cooldowns
def _cool_secs(code, fails):
    """Segundos de cooldown: auth = 1 h; 429 = 90 s; resto = 30 s; transitorios dobram a cada falha seguida."""
    if code in (401, 402, 403):
        return COOL_AUTH
    base = 90.0 if code == 429 else 30.0
    return min(COOL_MAX, base * (2 ** max(0, min(int(fails), 6))))


def _cool(p, secs, err):
    with _st_lock:
        s = _s(p)
        s["cool"] = time.time() + secs
        s["err"] = _clean(err)
        s["fails"] = s.get("fails", 0) + 1


def force_cooldown(p, secs=3600):  # usado pelos testes de fallback
    _cool(p, secs, "teste: cooldown forcado")


def clear_cooldown(p=None):
    with _st_lock:
        for k in ([p] if p else list(_st)):
            s = _s(k)
            s["cool"], s["err"], s["fails"] = 0.0, "", 0


class ProvErr(Exception):
    def __init__(self, msg, code=0, net=False):
        Exception.__init__(self, msg); self.code = code; self.net = net


def _left(timeout, deadline):
    """Timeout da proxima tentativa respeitando o orcamento; None = sem tempo para tentar."""
    if deadline is None:
        return timeout
    rem = deadline - time.monotonic()
    return None if rem < MIN_TRY_S else min(timeout, rem)


def _post(url, body, headers, timeout):
    req = urllib.request.Request(url, data=json.dumps(body).encode("utf-8"),
                                 headers=dict({"Content-Type": "application/json", "User-Agent": "PostitIA/1.0"}, **headers))
    try:
        with urllib.request.urlopen(req, timeout=max(1.0, float(timeout))) as r:
            raw = r.read(MAX_BODY + 1)
        if len(raw) > MAX_BODY:
            raise ProvErr("resposta grande demais", 502)
        j = json.loads(raw.decode("utf-8", "replace"))
        if not isinstance(j, dict):
            raise ProvErr("resposta invalida", 502)
        return j
    except ProvErr:
        raise
    except urllib.error.HTTPError as e:
        code = e.code
        try:
            e.close()      # devolve o socket ja (sessao longa nao acumula conexoes)
        except Exception:
            pass
        raise ProvErr("HTTP %s" % code, code)
    except (socket.timeout, TimeoutError):
        raise ProvErr("timeout", 0, net=True)
    except urllib.error.URLError as e:
        r = getattr(e, "reason", None)
        if isinstance(r, (socket.timeout, TimeoutError)):
            raise ProvErr("timeout", 0, net=True)
        raise ProvErr("sem conexao (%s)" % type(r).__name__, 0, net=True)
    except ValueError:
        raise ProvErr("resposta invalida", 502)
    except Exception as e:   # so o NOME da excecao: a mensagem poderia conter URL/cabecalho
        raise ProvErr(type(e).__name__, 0, net=isinstance(e, OSError))


def _gemini(prompt, system, max_tokens, json_mode, timeout, deadline=None):
    ks = gemini_keys()
    if not ks:
        raise ProvErr("sem chave")
    last = None
    with _st_lock:
        pref, turn = _s("gemini")["model"], _gem_turn[0]
    models = ([pref] if pref else []) + [m for m in GEMINI_MODELS if m != pref]
    for m in models[:2]:
        for i in range(min(3, len(ks))):
            t = _left(timeout, deadline)
            if t is None:
                raise last or ProvErr("sem tempo", 0, net=True)
            k = ks[(turn + i) % len(ks)]
            gen = {"maxOutputTokens": max_tokens, "temperature": 0.2, "thinkingConfig": {"thinkingLevel": "minimal"}}
            if json_mode:
                gen["responseMimeType"] = "application/json"
            body = {"contents": [{"parts": [{"text": prompt}]}], "generationConfig": gen}
            if system:
                body["systemInstruction"] = {"parts": [{"text": system}]}
            try:
                j = _post("https://generativelanguage.googleapis.com/v1beta/models/%s:generateContent" % m, body, {"x-goog-api-key": k}, t)
                txt = "".join(p.get("text", "") for p in j["candidates"][0]["content"]["parts"]).strip()
                if txt:
                    with _st_lock:
                        _gem_turn[0] = (turn + i + 1) % len(ks)
                    return txt, m
                last = ProvErr("resposta vazia", 502)
            except ProvErr as e:
                last = e
                if e.net:
                    raise          # rede/timeout: outra chave/modelo do mesmo host nao resolve
                if e.code == 400:
                    break          # modelo nao atende -> proximo modelo
                if e.code not in (429, 403, 500, 503) and e.code != 0:
                    break
            except (KeyError, IndexError, TypeError, AttributeError):
                last = ProvErr("resposta sem texto", 502)
    raise last or ProvErr("falha")


def _or_models(timeout=6):
    now = time.time()
    with _st_lock:
        if _or_cache["models"] and now - _or_cache["at"] < 3600:
            return list(_or_cache["models"])
        if now < _or_cache["retry"]:        # falhou ha pouco (ou outra thread ja esta buscando)
            return list(_or_cache["models"] or OR_PREFERRED)
        _or_cache["retry"] = now + 300
    try:
        req = urllib.request.Request("https://openrouter.ai/api/v1/models", headers={"User-Agent": "PostitIA/1.0"})
        with urllib.request.urlopen(req, timeout=max(1.0, float(timeout))) as r:
            ids = [m["id"] for m in json.loads(r.read(MAX_BODY).decode("utf-8", "replace")).get("data", [])]
        free = [i for i in ids if isinstance(i, str) and i.endswith(":free") and not i.startswith("~")]
        order = [m for m in OR_PREFERRED if m in free] + [m for m in free if m not in OR_PREFERRED and not re.search(r"toolcall|1\.7b|reasoning", m)]
        if order:
            with _st_lock:
                _or_cache["models"], _or_cache["at"] = order[:40], time.time()
    except Exception:
        pass
    with _st_lock:
        return list(_or_cache["models"] or OR_PREFERRED)


def _compat(url, key, models, prompt, system, max_tokens, timeout, extra=None, deadline=None):
    if not key:
        raise ProvErr("sem chave")
    msgs = ([{"role": "system", "content": system}] if system else []) + [{"role": "user", "content": prompt}]
    last = None
    for m in models[:4]:
        t = _left(timeout, deadline)
        if t is None:
            break
        try:
            j = _post(url, {"model": m, "max_tokens": max_tokens, "temperature": 0.2, "messages": msgs},
                      dict({"Authorization": "Bearer " + key}, **(extra or {})), t)
            ch = j.get("choices") or [{}]
            txt = ((ch[0] if isinstance(ch, list) and ch and isinstance(ch[0], dict) else {}).get("message") or {}).get("content") or ""
            txt = re.sub(r"<think>[\s\S]*?</think>", "", txt if isinstance(txt, str) else "").strip()
            if txt:
                return txt, m
            last = ProvErr("resposta vazia [%s]" % m, 502)
        except ProvErr as e:
            last = ProvErr("%s [%s]" % (e, m), e.code, e.net)
            if e.code in (401, 402) or e.net:
                break
        except (KeyError, IndexError, TypeError, AttributeError):
            last = ProvErr("resposta sem texto [%s]" % m, 502)
    raise last or ProvErr("sem tempo", 0, net=True)


def _call(p, prompt, system, max_tokens, json_mode, timeout, deadline=None):
    e = env()
    if p == "gemini":
        return _gemini(prompt, system, max_tokens, json_mode, timeout, deadline)
    if p == "openrouter":
        key = e.get("OPENROUTER_API_KEY")
        models = _or_models(min(6, _left(6, deadline) or MIN_TRY_S)) if key else OR_PREFERRED
        return _compat("https://openrouter.ai/api/v1/chat/completions", key, models, prompt, system,
                       max_tokens + 300, timeout, {"HTTP-Referer": "https://postit-ia.local", "X-Title": "Post-it IA"}, deadline)
    if p == "groq":
        return _compat("https://api.groq.com/openai/v1/chat/completions", e.get("GROQ_API_KEY"), GROQ_MODELS, prompt, system,
                       max_tokens + 300, timeout, None, deadline)
    raise ProvErr("desconhecido")


def available():
    return any(_has(p) for p in ("gemini", "openrouter", "groq"))


def complete(prompt, max_tokens=450, json_mode=False, timeout=18, system=None, mode="auto", budget=None):
    """Retorna (texto, rotulo_provedor, modelo). Lanca RuntimeError se TODOS falharem (chamador usa o local).
    timeout = por requisicao; budget = teto total em segundos (padrao 2,5x timeout, minimo 20 s)."""
    tried = []
    timeout = max(MIN_TRY_S, float(timeout))
    deadline = time.monotonic() + (float(budget) if budget else max(timeout * 2.5, 20.0))
    order = ORDER.get(mode, ORDER["auto"])
    for i, p in enumerate(order):
        if not _has(p):
            tried.append("%s: sem chave" % p); continue
        with _st_lock:
            cooling = _s(p)["cool"] > time.time()
        if cooling:
            tried.append("%s: cooldown" % p); continue
        if _left(timeout, deadline) is None:
            tried.append("%s: sem tempo" % p); continue
        # reserva orcamento para os provedores seguintes: um provedor lento/429 em loop nao "come" o fallback inteiro
        with _st_lock:
            now = time.time()
            nxt = sum(1 for q in order[i + 1:] if _has(q) and _s(q)["cool"] <= now)
        reserve = nxt * max(MIN_TRY_S * 3, min(timeout, 8.0))
        sub = deadline - reserve
        if sub - time.monotonic() < MIN_TRY_S * 2:
            sub = deadline
        try:
            txt, model = _call(p, prompt, system, max_tokens, json_mode, timeout, sub)
            with _st_lock:
                s = _s(p)
                s["model"], s["ok"], s["err"], s["fails"] = model, time.time(), "", 0
                _last["provider"], _last["model"] = LABEL[p], model
            return txt, LABEL[p], model
        except ProvErr as e:
            with _st_lock:
                fails = _s(p).get("fails", 0)
            _cool(p, _cool_secs(e.code, fails), e)
            tried.append("%s: %s" % (p, _clean(e)))
        except Exception as e:      # bug inesperado num provedor nao derruba o fallback
            _cool(p, 30.0, type(e).__name__)
            tried.append("%s: %s" % (p, type(e).__name__))
    raise RuntimeError("IA indispon\u00edvel (%s)" % "; ".join(tried))


_SEARCH_RE = re.compile(r"\b(pesquis|busque|buscar|procure|google|na internet|na web|not[i\u00ed]cia|cota[c\u00e7][a\u00e3]o|pre[c\u00e7]o atual|search)", re.I)


def wants_search(q):
    return bool(_SEARCH_RE.search(q or "")) and (_has("tavily") or _has("exa"))


def _search_ready(p):
    if not _has(p):
        return False
    with _st_lock:
        return _s(p)["cool"] < time.time()


def _hits(items, text_key):
    out = []
    for x in items if isinstance(items, list) else []:
        if isinstance(x, dict):
            out.append({"titulo": str(x.get("title") or "")[:200], "url": str(x.get("url") or "")[:500],
                        "trecho": str(x.get(text_key) or "")[:300]})
    return out


def search(q, n=4, timeout=12):
    """(fonte, [{titulo,url,trecho}]) ou None."""
    q = " ".join(str(q or "").split())[:400]
    if not q:
        return None
    e = env()
    if _search_ready("tavily"):
        try:
            j = _post("https://api.tavily.com/search", {"query": q, "max_results": n, "search_depth": "basic"},
                      {"Authorization": "Bearer " + e["TAVILY_API_KEY"]}, timeout)
            with _st_lock:
                s = _s("tavily"); s["ok"], s["err"], s["fails"] = time.time(), "", 0
            return "Tavily", _hits(j.get("results"), "content")
        except ProvErr as ex:
            _cool("tavily", 60, ex)
        except Exception as ex:
            _cool("tavily", 60, type(ex).__name__)
    if _search_ready("exa"):
        try:
            j = _post("https://api.exa.ai/search", {"query": q, "numResults": n, "contents": {"text": {"maxCharacters": 300}}},
                      {"x-api-key": e["EXA_API_KEY"]}, timeout)
            with _st_lock:
                s = _s("exa"); s["ok"], s["err"], s["fails"] = time.time(), "", 0
            return "Exa", _hits(j.get("results"), "text")
        except ProvErr as ex:
            _cool("exa", 60, ex)
        except Exception as ex:
            _cool("exa", 60, type(ex).__name__)
    return None


def status():
    """Lista segura (sem chaves) de provedores: nome, modelo, status ready/cooldown/sem chave."""
    out, now = [], time.time()
    for p in ("gemini", "openrouter", "groq", "tavily", "exa"):
        has = _has(p)
        with _st_lock:
            s = dict(_s(p))
        st = "sem chave" if not has else ("cooldown" if s["cool"] > now else "ready")
        model = s["model"] or {"gemini": GEMINI_MODELS[0], "openrouter": OR_PREFERRED[0], "groq": GROQ_MODELS[0]}.get(p, "search")
        out.append({"provider": p, "label": LABEL.get(p, p.capitalize()), "model": model, "status": st,
                    "error": _clean(s["err"]), "cooldown_s": max(0, int(s["cool"] - now)) if st == "cooldown" else 0})
    return out


def catalog_status():
    """Lista segura (sem valores) das APIs auxiliares ativas no catalogo Post-it IA."""
    e = env()
    out = []
    for key, label, var in CATALOG:
        present = bool(str(e.get(var) or "").strip())
        out.append({"provider": key, "label": label, "var": var, "status": "ready" if present else "sem chave"})
    return out


def last():
    with _st_lock:
        return dict(_last)
