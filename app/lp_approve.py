# -*- coding: utf-8 -*-
"""Aprovacao pelo celular via ntfy.sh (gratis, sem conta).

Fluxo: o Post-it publica no topico privado (aleatorio e longo) uma notificacao com
botoes Permitir / Negar. Cada botao e uma acao 'http' do ntfy que publica
'allow:<id>' ou 'deny:<id>' no topico de resposta (<topico>-r). O Post-it consulta
o topico de resposta a cada poucos segundos ate chegar a resposta ou o tempo acabar.
Tempo esgotado = negado. Nada aqui roda acao nenhuma: so devolve a decisao.
"""
import json
import secrets
import threading
import time
import urllib.parse
import urllib.request

DEFAULT_SERVER = "https://ntfy.sh"
TIMEOUT_S = 90
POLL_S = 3.0
UA = "PostitIA-approve/1.0"


def new_topic():
    """Topico privado: so letras/numeros/-/_ (regra do ntfy), 40+ caracteres aleatorios."""
    return "pi-" + secrets.token_urlsafe(30).replace("=", "")[:40]


def phone_cfg(cfg):
    p = cfg.setdefault("phone", {})
    p.setdefault("enabled", False)
    p.setdefault("topic", "")
    p.setdefault("server", DEFAULT_SERVER)
    p.setdefault("timeout", TIMEOUT_S)
    return p


def ready(cfg):
    p = phone_cfg(cfg)
    return bool(p.get("enabled") and p.get("topic"))


def reply_topic(topic):
    return topic + "-r"


def subscribe_url(cfg):
    p = phone_cfg(cfg)
    return "%s/%s" % (p["server"].rstrip("/"), p["topic"])


def _req(url, data=None, headers=None, timeout=15):
    h = {"User-Agent": UA}
    h.update(headers or {})
    req = urllib.request.Request(url, data=data, headers=h, method="POST" if data is not None else "GET")
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read(1 << 20).decode("utf-8", "replace")


def publish(server, topic, title, message, actions=None, priority=4, tags=None):
    body = {"topic": topic, "title": title[:120], "message": message[:1500], "priority": int(priority)}
    if tags:
        body["tags"] = list(tags)
    if actions:
        body["actions"] = actions
    return json.loads(_req(server.rstrip("/") + "/", json.dumps(body).encode("utf-8"),
                           {"Content-Type": "application/json"}) or "{}")


def poll_reply(server, rtopic, since, rid):
    """-> 'allow' | 'deny' | None. Uma consulta (poll=1) as mensagens desde `since`."""
    url = "%s/%s/json?poll=1&since=%d" % (server.rstrip("/"), urllib.parse.quote(rtopic), int(since))
    txt = _req(url, timeout=15)
    for ln in txt.splitlines():
        try:
            ev = json.loads(ln)
        except ValueError:
            continue
        if ev.get("event") != "message":
            continue
        msg = (ev.get("message") or "").strip().lower()
        if msg == "allow:" + rid:
            return "allow"
        if msg == "deny:" + rid:
            return "deny"
    return None


class Request:
    """Um pedido de aprovacao. result: None (esperando) | allow | deny | timeout | error:<msg> | cancel."""

    def __init__(self, cfg, desc, timeout=None):
        p = phone_cfg(cfg)
        self.server = p["server"] or DEFAULT_SERVER
        self.topic = p["topic"]
        self.rtopic = reply_topic(self.topic)
        self.desc = desc
        self.id = secrets.token_hex(5)
        self.timeout = float(timeout or p.get("timeout") or TIMEOUT_S)
        self.started = time.time()
        self.result = None
        self._cancel = threading.Event()
        self._done = threading.Event()

    def actions(self):
        url = "%s/%s" % (self.server.rstrip("/"), self.rtopic)
        return [
            {"action": "http", "label": "Permitir", "url": url, "method": "POST", "body": "allow:" + self.id, "clear": True},
            {"action": "http", "label": "Negar", "url": url, "method": "POST", "body": "deny:" + self.id, "clear": True},
        ]

    def cancel(self):
        self._cancel.set()

    def remaining(self):
        return max(0.0, self.timeout - (time.time() - self.started))

    def run(self, on_result=None):
        """Bloqueante (chame numa thread). Publica, espera e chama on_result(result)."""
        try:
            publish(self.server, self.topic, "Post-it: aprovar acao?",
                    "%s\n\nResponda em %d s (sem resposta = negado)." % (self.desc, int(self.timeout)),
                    self.actions(), priority=5, tags=["warning"])
        except Exception as e:
            self.result = "error:%s" % type(e).__name__
            self._finish(on_result)
            return self.result
        since = int(self.started) - 2
        while not self._cancel.is_set():
            if self.remaining() <= 0:
                self.result = "timeout"
                break
            try:
                r = poll_reply(self.server, self.rtopic, since, self.id)
            except Exception:
                r = None          # rede oscilou: tenta de novo ate o tempo acabar
            if r:
                self.result = r
                break
            self._cancel.wait(POLL_S)
        if self.result is None:
            self.result = "cancel"
        self._finish(on_result)
        return self.result

    def start(self, on_result=None):
        threading.Thread(target=self.run, args=(on_result,), daemon=True).start()
        return self

    def _finish(self, on_result):
        self._done.set()
        if on_result:
            try:
                on_result(self.result)
            except Exception:
                pass

    def wait(self, timeout=None):
        return self._done.wait(timeout)


def qr_matrix(text):
    """Matriz booleana do QR (lib 'qrcode' em vendor). None se a lib nao estiver disponivel."""
    try:
        import qrcode
    except Exception:
        return None
    q = qrcode.QRCode(border=2, error_correction=qrcode.constants.ERROR_CORRECT_M)
    q.add_data(text)
    q.make(fit=True)
    return q.get_matrix()
