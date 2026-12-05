# -*- coding: utf-8 -*-
"""Post-it IA - IA do chat (Gemini -> Groq -> OpenRouter, com visao) e ferramentas das APIs.
Reusa as chaves que o Post-it ja carrega via ai_router.env()/gemini_keys(). Nunca imprime valores de chave;
todo erro passa por ai_router._clean()."""
import base64
import hashlib
import io
import json
import os
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

import ai_router as R

GEMINI_CHAT = ["gemini-3.5-flash-lite", "gemini-flash-latest", "gemini-flash-lite-latest", "gemini-3.1-flash-lite"]
PER_TRY = {"gemini-flash-latest": 12.0}   # flash-latest anda sobrecarregado: tentativa curta
TIMEOUT = 25.0
COOLDOWN = 60.0
_cool = {}          # chave/ provedor -> ts
_cl = threading.Lock()
_turn = [0]


def _cooling(tag):
    with _cl:
        return _cool.get(tag, 0) > time.time()


def _set_cool(tag, secs=COOLDOWN):
    with _cl:
        _cool[tag] = time.time() + secs


def clean(e):
    return R._clean(str(e))


def _env(name):
    if name == "SHODAN_API_KEY":      # versao gratis: Shodan pago desligado, usa so o InternetDB (sem chave)
        return ""
    return str(R.env().get(name) or "").strip()


# ---------------------------------------------------------------- HTTP
def _get(url, headers=None, timeout=20):
    req = urllib.request.Request(url, headers=dict({"User-Agent": "PostitIA/1.0"}, **(headers or {})))
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read(R.MAX_BODY).decode("utf-8", "replace"))
    except urllib.error.HTTPError as e:
        code = e.code
        try:
            body = e.read(400).decode("utf-8", "replace")
        except Exception:
            body = ""
        e.close()
        raise R.ProvErr("HTTP %s %s" % (code, R._clean(body, 160)), code)
    except Exception as e:
        raise R.ProvErr(type(e).__name__, 0, net=True)


def _post_raw(url, data, headers, timeout=60):
    req = urllib.request.Request(url, data=data, headers=dict({"User-Agent": "PostitIA/1.0"}, **headers))
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read(R.MAX_BODY).decode("utf-8", "replace"))
    except urllib.error.HTTPError as e:
        code = e.code
        try:
            body = e.read(400).decode("utf-8", "replace")
        except Exception:
            body = ""
        e.close()
        raise R.ProvErr("HTTP %s %s" % (code, R._clean(body, 160)), code)
    except Exception as e:
        raise R.ProvErr(type(e).__name__, 0, net=True)


# ---------------------------------------------------------------- imagens
def image_part(path, max_side=1280):
    """Le imagem, reduz e devolve (mime, base64)."""
    from PIL import Image
    with Image.open(path) as src:          # fecha o arquivo ja (nao trava o print/anexo no disco)
        im = src.convert("RGB") if src.mode not in ("RGB", "L") else src.copy()
    im.thumbnail((max_side, max_side))
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=82)
    im.close()
    return "image/jpeg", base64.b64encode(buf.getvalue()).decode("ascii")


IMG_EXT = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif"}
TXT_EXT = {".txt", ".md", ".py", ".js", ".ts", ".json", ".csv", ".log", ".html", ".css", ".xml", ".yml", ".yaml",
           ".ini", ".cfg", ".ps1", ".bat", ".sql", ".go", ".java", ".c", ".cpp", ".h", ".cs", ".lua", ".tsx", ".env.example"}


def is_image(path):
    return os.path.splitext(path)[1].lower() in IMG_EXT


def file_text(path, limit=12000):
    ext = os.path.splitext(path)[1].lower()
    if ext == ".pdf":
        return "(PDF anexado: %s - leitura de PDF nao suportada; mande print ou texto)" % os.path.basename(path)
    if ext not in TXT_EXT and os.path.getsize(path) > 200_000:
        return "(arquivo %s, %d KB - binario, so o nome foi enviado)" % (os.path.basename(path), os.path.getsize(path) // 1024)
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            t = f.read(limit + 1)
    except OSError as e:
        return "(nao consegui ler %s: %s)" % (os.path.basename(path), type(e).__name__)
    if "\x00" in t[:2000]:
        return "(arquivo binario %s - so o nome foi enviado)" % os.path.basename(path)
    return "[Arquivo %s]\n%s%s" % (os.path.basename(path), t[:limit], "\n...(cortado)" if len(t) > limit else "")


# ---------------------------------------------------------------- LLM
def _gemini_chat(system, history, user_text, images, json_mode, deadline):
    keys = R.gemini_keys()
    if not keys:
        raise R.ProvErr("sem chave")
    contents = []
    for m in history:
        contents.append({"role": "user" if m["role"] == "user" else "model", "parts": [{"text": m["text"][:4000]}]})
    parts = [{"text": user_text}]
    for mime, b64 in images:
        parts.append({"inline_data": {"mime_type": mime, "data": b64}})
    contents.append({"role": "user", "parts": parts})
    gen = {"maxOutputTokens": 1400, "temperature": 0.3}
    if json_mode:
        gen["responseMimeType"] = "application/json"
    body = {"contents": contents, "generationConfig": gen}
    if system:
        body["systemInstruction"] = {"parts": [{"text": system}]}
    last = None
    for m in GEMINI_CHAT:
        tried = 0
        for i in range(len(keys)):
            idx = (_turn[0] + i) % len(keys)
            tag = "gk%d" % idx
            if _cooling(tag):
                continue
            left = deadline - time.monotonic()
            if left < 3:
                raise last or R.ProvErr("sem tempo", 0, net=True)
            tried += 1
            try:
                j = R._post("https://generativelanguage.googleapis.com/v1beta/models/%s:generateContent" % m, body,
                            {"x-goog-api-key": keys[idx]}, min(PER_TRY.get(m, TIMEOUT), left))
                cand = (j.get("candidates") or [{}])[0]
                txt = "".join(p.get("text", "") for p in (cand.get("content") or {}).get("parts", []) if not p.get("thought")).strip()
                if txt:
                    _turn[0] = (idx + 1) % len(keys)
                    return txt, m
                last = R.ProvErr("resposta vazia", 502)
                break
            except R.ProvErr as e:
                last = e
                if e.code in (429,) or e.code >= 500:
                    _set_cool(tag)
                    continue
                if e.net:
                    _set_cool(tag, 20)
                    break
                break          # 400/404: proximo modelo
            if tried >= 3:
                break
    raise last or R.ProvErr("gemini falhou")


def _compat_chat(prov, system, history, user_text, json_mode, deadline, or_model=None):
    e = R.env()
    if prov == "groq":
        url, key, models, extra = "https://api.groq.com/openai/v1/chat/completions", e.get("GROQ_API_KEY"), R.GROQ_MODELS, {}
    else:
        key = e.get("OPENROUTER_API_KEY")
        url, extra = "https://openrouter.ai/api/v1/chat/completions", {"HTTP-Referer": "https://postit-ia.local", "X-Title": "Post-it IA"}
        try:
            models = R._or_models(6) if key else R.OR_PREFERRED
        except Exception:
            models = R.OR_PREFERRED
        if or_model:
            models = [or_model] + [m for m in models if m != or_model]
    if not key:
        raise R.ProvErr("sem chave")
    msgs = [{"role": "system", "content": system}] if system else []
    for m in history:
        msgs.append({"role": "user" if m["role"] == "user" else "assistant", "content": m["text"][:4000]})
    msgs.append({"role": "user", "content": user_text})
    last = None
    for model in list(models)[:3]:
        left = deadline - time.monotonic()
        if left < 3:
            break
        body = {"model": model, "messages": msgs, "max_tokens": 1400, "temperature": 0.3}
        if json_mode and prov == "groq":
            body["response_format"] = {"type": "json_object"}
        try:
            h = dict({"Authorization": "Bearer " + key}, **extra)
            j = R._post(url, body, h, min(TIMEOUT, left))
            txt = ((j.get("choices") or [{}])[0].get("message") or {}).get("content") or ""
            txt = re.sub(r"(?s)<think>.*?</think>", "", txt).strip()
            if txt:
                return txt, model
            last = R.ProvErr("resposta vazia", 502)
        except R.ProvErr as ex:
            last = ex
            if ex.code == 429 or ex.code >= 500 or ex.net:
                if ex.code == 429 or ex.code >= 500:
                    _set_cool(prov)
                if ex.net:
                    break
    raise last or R.ProvErr("falhou")


LABEL = {"gemini": "Gemini", "groq": "Groq", "openrouter": "OpenRouter"}


def chat(system, history, user_text, images=(), json_mode=False, provider="auto", budget=60.0, only=False, or_model=None):
    """-> (texto, provedor, modelo). Gemini primeiro (unico com visao), depois Groq e OpenRouter (:free).
    only=True: usa SO o provedor pedido (seletor de modelo do chat), sem cair para os outros."""
    order = ["gemini", "groq", "openrouter"]
    if provider in order:
        order = [provider] if only else [provider] + [p for p in order if p != provider]
    deadline = time.monotonic() + budget
    errs = []
    for p in order:
        if p != "gemini" and not only and _cooling(p):
            errs.append("%s: pausa 60s" % p)
            continue
        try:
            if p == "gemini":
                txt, m = _gemini_chat(system, history, user_text, images, json_mode, deadline)
            else:
                ut = user_text
                if images:
                    ut += "\n(Obs: %d imagem(ns) anexada(s) nao puderam ser vistas por este modelo.)" % len(images)
                txt, m = _compat_chat(p, system, history, ut, json_mode, deadline, or_model=or_model)
            return txt, LABEL[p], m
        except R.ProvErr as e:
            errs.append("%s: %s" % (p, clean(e)))
        except Exception as e:
            errs.append("%s: %s" % (p, type(e).__name__))
    raise RuntimeError("Nenhuma IA respondeu (%s)" % "; ".join(errs))


def parse_json(txt):
    t = txt.strip()
    t = re.sub(r"^```(?:json)?\s*|\s*```$", "", t)
    try:
        return json.loads(t)
    except Exception:
        m = re.search(r"\{.*\}", t, re.S)
        if m:
            try:
                return json.loads(m.group(0))
            except Exception:
                pass
    return None


# ---------------------------------------------------------------- ferramentas das APIs
def web_search(q, provider=None, n=5):
    """-> (fonte, [{titulo,url,trecho}]) com cache de 5 min."""
    q = " ".join(str(q).split())[:400]
    return _cached("ws-%s-%d" % (provider, n), q, lambda: _web_search(q, provider, n))


def _web_search(q, provider=None, n=5):
    q = " ".join(str(q).split())[:400]
    if provider == "exa":
        k = _env("EXA_API_KEY")
        if not k:
            raise RuntimeError("Exa sem chave")
        j = R._post("https://api.exa.ai/search", {"query": q, "numResults": n, "contents": {"text": {"maxCharacters": 400}}},
                    {"x-api-key": k}, 15)
        return "Exa", R._hits(j.get("results"), "text")
    if provider == "tavily":
        k = _env("TAVILY_API_KEY")
        if not k:
            raise RuntimeError("Tavily sem chave")
        j = R._post("https://api.tavily.com/search", {"query": q, "max_results": n, "search_depth": "basic"},
                    {"Authorization": "Bearer " + k}, 15)
        return "Tavily", R._hits(j.get("results"), "content")
    r = R.search(q, n=n, timeout=15)
    if not r:
        raise RuntimeError("busca indisponivel (Tavily e Exa falharam)")
    return r


def firecrawl(url, limit=7000):
    k = _env("FIRECRAWL_API_KEY")
    if not k:
        raise RuntimeError("Firecrawl sem chave")
    j = R._post("https://api.firecrawl.dev/v1/scrape", {"url": url, "formats": ["markdown"], "onlyMainContent": True},
                {"Authorization": "Bearer " + k}, 45)
    d = j.get("data") or {}
    md = d.get("markdown") or ""
    title = (d.get("metadata") or {}).get("title") or url
    return title, md[:limit]


def deepgram(wav_path):
    k = _env("DEEPGRAM_API_KEY")
    if not k:
        raise RuntimeError("Deepgram sem chave")
    with open(wav_path, "rb") as f:
        data = f.read()
    last = None
    for model in ("nova-3", "nova-2"):
        try:
            j = _post_raw("https://api.deepgram.com/v1/listen?model=%s&language=pt-BR&smart_format=true&punctuate=true" % model,
                          data, {"Authorization": "Token " + k, "Content-Type": "audio/wav"}, 60)
            alt = j["results"]["channels"][0]["alternatives"][0]
            return (alt.get("transcript") or "").strip()
        except R.ProvErr as e:
            last = e
            if e.code not in (400, 404):
                break
        except (KeyError, IndexError, TypeError):
            last = RuntimeError("resposta sem texto")
    raise RuntimeError("Deepgram: %s" % clean(last))


def _cloudinary_parts():
    u = _env("CLOUDINARY_URL")
    m = re.match(r"cloudinary://([^:]+):([^@]+)@(.+)$", u)
    if not m:
        raise RuntimeError("CLOUDINARY_URL ausente/invalida")
    return m.group(1), m.group(2), m.group(3).strip("/")


def cloudinary_upload(path):
    key, secret, cloud = _cloudinary_parts()
    ts = str(int(time.time()))
    params = {"folder": "postit-postit", "timestamp": ts}
    to_sign = "&".join("%s=%s" % (k, params[k]) for k in sorted(params)) + secret
    sig = hashlib.sha1(to_sign.encode()).hexdigest()
    fields = dict(params, api_key=key, signature=sig)
    bnd = "----postit" + uuid.uuid4().hex
    body = io.BytesIO()
    for k, v in fields.items():
        body.write(("--%s\r\nContent-Disposition: form-data; name=\"%s\"\r\n\r\n%s\r\n" % (bnd, k, v)).encode())
    with open(path, "rb") as f:
        data = f.read()
    body.write(("--%s\r\nContent-Disposition: form-data; name=\"file\"; filename=\"%s\"\r\nContent-Type: application/octet-stream\r\n\r\n"
                % (bnd, os.path.basename(path))).encode())
    body.write(data)
    body.write(("\r\n--%s--\r\n" % bnd).encode())
    rtype = "image" if is_image(path) else "auto"
    j = _post_raw("https://api.cloudinary.com/v1_1/%s/%s/upload" % (cloud, rtype), body.getvalue(),
                  {"Content-Type": "multipart/form-data; boundary=" + bnd}, 90)
    return j.get("secure_url") or j.get("url") or ""


EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
DOMAIN_RE = re.compile(r"(?:https?://)?(?:www\.)?([a-z0-9-]+(?:\.[a-z0-9-]+)+)", re.I)
IP_RE = re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b")


def hunter(q):
    k = _env("HUNTER_API_KEY")
    if not k:
        raise RuntimeError("Hunter sem chave")
    q = q.strip()
    em = EMAIL_RE.search(q)
    if em:
        j = _get("https://api.hunter.io/v2/email-verifier?" + urllib.parse.urlencode({"email": em.group(0), "api_key": k}))
        d = j.get("data") or {}
        return "E-mail %s: %s (score %s, MX %s, SMTP %s)" % (em.group(0), d.get("result") or d.get("status"), d.get("score"),
                                                            d.get("mx_records"), d.get("smtp_check"))
    dm = DOMAIN_RE.search(q)
    if not dm:
        raise RuntimeError("copie um e-mail ou dominio")
    j = _get("https://api.hunter.io/v2/domain-search?" + urllib.parse.urlencode({"domain": dm.group(1), "api_key": k, "limit": 10}))
    d = j.get("data") or {}
    ems = ["%s (%s%s)" % (x.get("value"), x.get("position") or x.get("type") or "-", ", %s%%" % x.get("confidence") if x.get("confidence") else "")
           for x in d.get("emails") or []]
    return "Dominio %s - %s | padrao: %s | e-mails: %s" % (dm.group(1), d.get("organization") or "?", d.get("pattern") or "?",
                                                         "; ".join(ems) or "nenhum encontrado")


def _internetdb(ip):
    """InternetDB da Shodan: gratis, sem chave."""
    try:
        j = _get("https://internetdb.shodan.io/%s" % urllib.parse.quote(ip), timeout=15)
    except R.ProvErr as e:
        if e.code == 404:
            return "nada indexado para %s (nenhuma porta exposta vista) - InternetDB" % ip
        raise
    def lst(k, n=15):
        v = j.get(k) or []
        return ", ".join(str(x) for x in v[:n]) or "-"
    return ("%s (InternetDB gratis): portas %s | vulns %s | hostnames %s | cpes %s | tags %s"
            % (ip, lst("ports"), lst("vulns", 10), lst("hostnames", 6), lst("cpes", 6), lst("tags")))


_SHODAN_PLAN = {"at": 0, "plan": None}


def shodan_plan():
    """Plano da chave via /api-info (cache 1 h). None se sem chave/erro."""
    k = _env("SHODAN_API_KEY")
    if not k:
        return None
    if time.time() - _SHODAN_PLAN["at"] < 3600:
        return _SHODAN_PLAN["plan"]
    try:
        j = _get("https://api.shodan.io/api-info?" + urllib.parse.urlencode({"key": k}), timeout=10)
        plan = {"plan": j.get("plan") or "?", "query_credits": j.get("query_credits"), "scan_credits": j.get("scan_credits"),
                "member": bool(j.get("plan") not in (None, "", "oss") and (j.get("query_credits") or 0) > 0)}
    except Exception:
        plan = None
    _SHODAN_PLAN.update(at=time.time(), plan=plan)
    return plan


def _shodan_ip(ip, k, host=None):
    pre = (host + " -> ") if host else ""
    if k:
        try:
            j = _get("https://api.shodan.io/shodan/host/%s?%s" % (urllib.parse.quote(ip), urllib.parse.urlencode({"key": k, "minify": "true"})))
            return "Shodan %s%s: org %s, ISP %s, %s/%s, portas %s, vulns %s, atualizado %s" % (
                pre, ip, j.get("org"), j.get("isp"), j.get("city"), j.get("country_name"),
                ",".join(str(p) for p in (j.get("ports") or [])[:20]) or "-", len(j.get("vulns") or []),
                str(j.get("last_update", ""))[:10])
        except R.ProvErr as e:
            if e.code == 404:
                return "Shodan: %s%s sem dados indexados (nada exposto visto)" % (pre, ip)
            if e.code not in (401, 402, 403, 429):
                raise
    # plano gratis (403 "Requires membership") ou sem chave: InternetDB
    return "Shodan %s%s" % (pre, _internetdb(ip)) + ("" if not k else "\n(Sua chave e do plano gratis: busca detalhada exige membership; usei o InternetDB.)")


def shodan(q):
    """IP -> host (ou InternetDB no plano gratis). Dominio -> /dns/resolve -> IP."""
    k = _env("SHODAN_API_KEY")
    q = (q or "").strip()
    ipm = IP_RE.search(q)
    try:
        if ipm:
            return _shodan_ip(ipm.group(0), k)
        dm = DOMAIN_RE.search(q)
        if not dm:
            raise RuntimeError("copie um IP ou dominio")
        host = dm.group(1)
        ip = None
        if k:
            try:
                j = _get("https://api.shodan.io/dns/resolve?" + urllib.parse.urlencode({"hostnames": host, "key": k}))
                ip = j.get(host)
            except R.ProvErr:
                ip = None
        if not ip:
            import socket
            try:
                ip = socket.gethostbyname(host)
            except OSError:
                return "Shodan: nao consegui resolver %s" % host
        return _shodan_ip(ip, k, host)
    except R.ProvErr as e:
        return "Shodan nao respondeu agora (%s). Tente de novo em instantes." % (
            "limite de consultas" if e.code == 429 else "sem conexao" if e.net else "erro %s" % e.code)


# ---------------------------------------------------------------- funcoes especificas por API
_SCACHE = {}      # busca repetida em 5 min nao gasta cota (max 40 entradas)


def _cached(tag, q, fn):
    key = (tag, " ".join(str(q).lower().split()))
    hit = _SCACHE.get(key)
    if hit and time.time() - hit[0] < 300:
        return hit[1]
    res = fn()
    if len(_SCACHE) >= 40:
        _SCACHE.pop(min(_SCACHE, key=lambda k: _SCACHE[k][0]), None)
    _SCACHE[key] = (time.time(), res)
    return res


def tavily_answer(q, n=5):
    return _cached("tavily_answer%d" % n, q, lambda: _tavily_answer(q, n))


def _tavily_answer(q, n=5):
    """Tavily com resposta pronta (include_answer)."""
    k = _env("TAVILY_API_KEY")
    if not k:
        raise RuntimeError("Tavily sem chave")
    j = R._post("https://api.tavily.com/search", {"query": q[:400], "max_results": n, "search_depth": "basic",
                                                   "include_answer": "basic"}, {"Authorization": "Bearer " + k}, 20)
    return (j.get("answer") or "").strip(), R._hits(j.get("results"), "content")


def exa_deep(q, n=6):
    """Busca semantica/profunda do Exa, com resumo de cada resultado."""
    k = _env("EXA_API_KEY")
    if not k:
        raise RuntimeError("Exa sem chave")
    last = None
    for typ in ("deep", "neural", "auto"):
        try:
            j = R._post("https://api.exa.ai/search", {"query": q[:400], "type": typ, "numResults": n,
                                                      "contents": {"text": {"maxCharacters": 500}}},
                        {"x-api-key": k}, 40 if typ == "deep" else 20)
            return typ, R._hits(j.get("results"), "text")
        except R.ProvErr as e:
            last = e
            if e.code not in (400, 422):
                break
    raise RuntimeError("Exa: %s" % clean(last))


def exa_similar(url, n=6):
    k = _env("EXA_API_KEY")
    if not k:
        raise RuntimeError("Exa sem chave")
    j = R._post("https://api.exa.ai/findSimilar", {"url": url, "numResults": n, "contents": {"text": {"maxCharacters": 300}}},
                {"x-api-key": k}, 25)
    return R._hits(j.get("results"), "text")


def _multipart(fields, file_field, path, mime="application/octet-stream"):
    bnd = "----postit" + uuid.uuid4().hex
    b = io.BytesIO()
    for k, v in fields.items():
        b.write(("--%s\r\nContent-Disposition: form-data; name=\"%s\"\r\n\r\n%s\r\n" % (bnd, k, v)).encode())
    with open(path, "rb") as f:
        data = f.read()
    b.write(("--%s\r\nContent-Disposition: form-data; name=\"%s\"; filename=\"%s\"\r\nContent-Type: %s\r\n\r\n"
             % (bnd, file_field, os.path.basename(path), mime)).encode())
    b.write(data)
    b.write(("\r\n--%s--\r\n" % bnd).encode())
    return b.getvalue(), "multipart/form-data; boundary=" + bnd


def groq_whisper(path):
    """Transcricao rapida no Groq (Whisper) - usada nos comandos de voz."""
    k = _env("GROQ_API_KEY")
    if not k:
        raise RuntimeError("Groq sem chave")
    last = None
    for model in ("whisper-large-v3-turbo", "whisper-large-v3"):
        body, ct = _multipart({"model": model, "language": "pt", "response_format": "json"}, "file", path, "audio/wav")
        try:
            j = _post_raw("https://api.groq.com/openai/v1/audio/transcriptions", body,
                          {"Authorization": "Bearer " + k, "Content-Type": ct}, 40)
            return (j.get("text") or "").strip()
        except R.ProvErr as e:
            last = e
            if e.code not in (400, 404):
                break
    raise RuntimeError("Groq Whisper: %s" % clean(last))


AUDIO_MIME = {".wav": "audio/wav", ".mp3": "audio/mpeg", ".m4a": "audio/mp4", ".ogg": "audio/ogg", ".opus": "audio/ogg",
              ".flac": "audio/flac", ".webm": "audio/webm", ".mp4": "video/mp4", ".aac": "audio/aac", ".wma": "audio/x-ms-wma"}


def deepgram_file(path):
    k = _env("DEEPGRAM_API_KEY")
    if not k:
        raise RuntimeError("Deepgram sem chave")
    if os.path.getsize(path) > 200 * 2**20:
        raise RuntimeError("arquivo maior que 200 MB")
    mime = AUDIO_MIME.get(os.path.splitext(path)[1].lower(), "application/octet-stream")
    with open(path, "rb") as f:
        data = f.read()
    last = None
    for model in ("nova-3", "nova-2"):
        try:
            j = _post_raw("https://api.deepgram.com/v1/listen?model=%s&language=pt-BR&smart_format=true&punctuate=true&paragraphs=true" % model,
                          data, {"Authorization": "Token " + k, "Content-Type": mime}, 300)
            alt = j["results"]["channels"][0]["alternatives"][0]
            para = ((alt.get("paragraphs") or {}).get("transcript") or "").strip()
            return para or (alt.get("transcript") or "").strip()
        except R.ProvErr as e:
            last = e
            if e.code not in (400, 404):
                break
        except (KeyError, IndexError, TypeError):
            last = RuntimeError("resposta sem texto")
    raise RuntimeError("Deepgram: %s" % clean(last))


def hunter_finder(domain, first, last):
    k = _env("HUNTER_API_KEY")
    if not k:
        raise RuntimeError("Hunter sem chave")
    j = _get("https://api.hunter.io/v2/email-finder?" + urllib.parse.urlencode(
        {"domain": domain, "first_name": first, "last_name": last, "api_key": k}))
    d = j.get("data") or {}
    if not d.get("email"):
        return "Hunter: nenhum e-mail encontrado para %s %s em %s" % (first, last, domain)
    return "Hunter: %s (confianca %s%%, %s)" % (d.get("email"), d.get("score"), d.get("position") or "cargo ?")


def shodan_myip():
    k = _env("SHODAN_API_KEY")
    ip = None
    if k:
        try:
            ip = _get("https://api.shodan.io/tools/myip?" + urllib.parse.urlencode({"key": k}))
        except R.ProvErr:
            ip = None
    if not ip:
        try:
            ip = _get("https://api.ipify.org?format=json").get("ip")
        except Exception:
            raise RuntimeError("nao consegui descobrir seu IP publico agora")
    ip = (ip if isinstance(ip, str) else str(ip)).strip().strip('"')
    plan = shodan_plan()
    if ":" in ip:      # IPv6: Shodan/InternetDB consultam IPv4 -> busca o IPv4 publico tambem
        try:
            v4 = _get("https://api.ipify.org?format=json").get("ip")
        except Exception:
            v4 = None
        if v4 and IP_RE.match(v4):
            ip = "%s (IPv6: %s)" % (v4, ip)
            info = _shodan_ip(v4, k)
        else:
            info = "So IPv6 disponivel - Shodan/InternetDB consultam IPv4"
    else:
        info = _shodan_ip(ip, k)
    pl = "" if not plan else "\nPlano Shodan: %s (creditos de busca: %s)%s" % (
        plan["plan"], plan.get("query_credits"), "" if plan["member"] else " - busca/filtros exigem membership")
    return "Seu IP publico: %s\n%s%s" % (ip, info, pl)


def openrouter_free_models():
    try:
        return R._or_models(8)
    except Exception:
        return list(R.OR_PREFERRED)


def openrouter_ask(prompt, model=None, system=None):
    key = _env("OPENROUTER_API_KEY")
    models = ([model] if model else []) + [m for m in openrouter_free_models() if m != model]
    txt, m = R._compat("https://openrouter.ai/api/v1/chat/completions", key, models, prompt, system, 1400, 30,
                       {"HTTP-Referer": "https://postit-ia.local", "X-Title": "Post-it IA"}, time.monotonic() + 60)
    return txt, m


def gemini_task(instruction, text="", images=()):
    """Tarefa unica no Gemini (resumo, traducao, analise de imagem). -> (texto, modelo)"""
    txt, _p, m = chat("Voce e o assistente do Post-it IA, assistente em portugues do Brasil. Seja direta e util.", [],
                      instruction + ("\n\n" + text[:20000] if text else ""), images=images, provider="gemini", budget=50)
    return txt, "%s/%s" % (_p, m)


def groq_fast(prompt):
    txt, p, m = chat("Responda em portugues do Brasil, curto e direto.", [], prompt[:12000], provider="groq", budget=30)
    return txt, "%s/%s" % (p, m)
