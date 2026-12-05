# -*- coding: utf-8 -*-
"""Post-it IA - catalogo de ferramentas por API (cada uma com atalho proprio, liga/desliga e chamavel pelo chat)
e acoes de PC permitidas (allowlist). Acoes arriscadas pedem confirmacao no chat."""
import glob
import json
import os
import re
import subprocess
import time
import webbrowser

import lp_ai as AI
import lp_core as C

CREATE_NO_WINDOW = 0x08000000
HOME = os.path.expanduser("~")
PRINTS = os.path.join(HOME, "Pictures", "PostitIA-Prints")

# ---------------------------------------------------------------- ferramentas das 10 APIs
# input: clip (texto copiado), url (URL copiada), image (imagem/arquivo copiado ou print), shot (print da tela),
#        file_audio / file_any (seletor), mic (gravar microfone), person (nome + dominio), model (escolher modelo), none
TOOLS = [
    # id, api, rotulo, atalho padrao, input
    ("gemini_vision", "Gemini", "Analisar imagem/print copiado (visao)", "Ctrl+Alt+G", "image"),
    ("gemini_summary", "Gemini", "Resumir texto copiado", "Win+Alt+A", "clip"),
    ("gemini_translate", "Gemini", "Traduzir texto copiado (PT<->EN)", "Win+Alt+L", "clip"),
    ("groq_fast", "Groq", "Resposta rapida (texto copiado)", "Ctrl+Alt+A", "clip"),
    ("groq_voice", "Groq", "Comando de voz (Whisper -> chat)", "Win+Alt+C", "mic"),
    ("or_ask", "OpenRouter", "Perguntar ao modelo escolhido", "Ctrl+Alt+Shift+O", "clip"),
    ("or_model", "OpenRouter", "Escolher modelo gratis", "Win+Alt+O", "model"),
    ("tavily_answer", "Tavily", "Pesquisa rapida com resposta", "Ctrl+Alt+S", "clip"),
    ("exa_deep", "Exa", "Busca profunda/semantica", "Win+Alt+E", "clip"),
    ("exa_similar", "Exa", "Paginas parecidas com a URL copiada", "Win+Alt+X", "url"),
    ("fc_markdown", "Firecrawl", "URL copiada -> markdown (copia)", "Ctrl+Alt+F", "url"),
    ("fc_summary", "Firecrawl", "URL copiada -> resumo no chat", "Win+Alt+U", "url"),
    ("hunter_domain", "Hunter.io", "E-mails do dominio copiado", "Win+Alt+H", "clip"),
    ("hunter_verify", "Hunter.io", "Verificar e-mail copiado", "Ctrl+Alt+Shift+J", "clip"),
    ("hunter_find", "Hunter.io", "Achar e-mail (nome + dominio)", "Win+Alt+J", "person"),
    ("cl_clip", "Cloudinary", "Subir imagem/arquivo copiado -> link", "Ctrl+Alt+U", "image"),
    ("cl_shot", "Cloudinary", "Print da tela -> link", "Win+Alt+Z", "shot"),
    ("cl_file", "Cloudinary", "Escolher arquivo -> link", "Ctrl+Alt+Shift+Y", "file_any"),
    ("shodan_lookup", "Shodan", "Consultar IP/dominio copiado (InternetDB gratis, sem chave)", "Ctrl+Alt+Shift+I", "clip"),
    ("shodan_myip", "Shodan", "Meu IP publico + exposicao", "Ctrl+Alt+Shift+X", "none"),
]
TOOL = {t[0]: t for t in TOOLS}
API_VARS = {"Gemini": "GEMINI_API_KEY", "Groq": "GROQ_API_KEY", "OpenRouter": "OPENROUTER_API_KEY",
            "Tavily": "TAVILY_API_KEY", "Exa": "EXA_API_KEY", "Firecrawl": "FIRECRAWL_API_KEY",
            "Hunter.io": "HUNTER_API_KEY", "Cloudinary": "CLOUDINARY_URL", "Shodan": ""}


def _hits_text(hits):
    return "\n".join("%d. %s\n   %s\n   %s" % (i + 1, h["titulo"], h["url"], h["trecho"][:220].replace("\n", " "))
                     for i, h in enumerate(hits)) or "(sem resultados)"


def run_tool(tid, arg, cfg=None):
    """Executa uma ferramenta (em thread). arg = texto/URL/caminho/(dominio,nome,sobrenome).
    -> dict(title, text, copy=None, model=None, chat=True, followup=None)"""
    cfg = cfg or {}
    a = arg if not isinstance(arg, str) else arg.strip()
    if tid == "gemini_vision":
        imgs = [AI.image_part(a)] if a and os.path.isfile(a) and AI.is_image(a) else []
        if not imgs:
            if a and os.path.isfile(a):
                txt, m = AI.gemini_task("Analise este arquivo e diga o essencial:", AI.file_text(a))
                return dict(title="Gemini - arquivo", text=txt, model=m)
            raise RuntimeError("copie uma imagem (ou print) primeiro")
        txt, m = AI.gemini_task("Descreva e analise esta imagem em portugues. Se tiver texto, transcreva o importante. "
                                "Se for um erro/tela, explique e diga como resolver.", images=imgs)
        return dict(title="Gemini - imagem", text=txt, model=m)
    if tid == "gemini_summary":
        if not a:
            raise RuntimeError("copie um texto primeiro")
        txt, m = AI.gemini_task("Resuma em topicos curtos (portugues), com a conclusao principal no inicio:", a)
        return dict(title="Gemini - resumo", text=txt, model=m, copy=txt)
    if tid == "gemini_translate":
        if not a:
            raise RuntimeError("copie um texto primeiro")
        txt, m = AI.gemini_task("Traduza. Se o texto estiver em portugues, traduza para ingles; senao, para portugues do Brasil. "
                                "Devolva so a traducao.", a)
        return dict(title="Gemini - traducao", text=txt, model=m, copy=txt)
    if tid == "groq_fast":
        if not a:
            raise RuntimeError("copie uma pergunta/texto primeiro")
        txt, m = AI.groq_fast(a)
        return dict(title="Groq - resposta rapida", text=txt, model=m, copy=txt)
    if tid == "groq_voice":
        txt = AI.groq_whisper(a)
        if not txt:
            raise RuntimeError("nao entendi o audio")
        return dict(title="Groq Whisper - comando de voz", text="Voce disse: " + txt, model="Groq/whisper", followup=txt)
    if tid == "or_ask":
        if not a:
            raise RuntimeError("copie uma pergunta/texto primeiro")
        txt, m = AI.openrouter_ask(a, cfg.get("or_model") or None, "Responda em portugues do Brasil.")
        return dict(title="OpenRouter", text=txt, model="OpenRouter/" + m, copy=txt)
    if tid == "or_model":
        return dict(title="OpenRouter - modelos", text="\n".join(AI.openrouter_free_models()[:25]), chat=False)
    if tid == "tavily_answer":
        if not a:
            raise RuntimeError("copie o que quer pesquisar")
        ans, hits = AI.tavily_answer(a)
        return dict(title="Tavily: " + a[:60], text=(("Resposta: " + ans + "\n\n") if ans else "") + _hits_text(hits), model="Tavily")
    if tid == "exa_deep":
        if not a:
            raise RuntimeError("copie o que quer pesquisar")
        typ, hits = AI.exa_deep(a)
        return dict(title="Exa (%s): %s" % (typ, a[:50]), text=_hits_text(hits), model="Exa/" + typ)
    if tid == "exa_similar":
        u = _url(a)
        return dict(title="Exa - parecidas com " + u[:50], text=_hits_text(AI.exa_similar(u)), model="Exa")
    if tid == "fc_markdown":
        u = _url(a)
        title, md = AI.firecrawl(u, limit=60000)
        return dict(title="Firecrawl: " + title[:60], text=md[:3000] + ("\n...(markdown completo copiado)" if len(md) > 3000 else ""),
                    copy=md, model="Firecrawl")
    if tid == "fc_summary":
        u = _url(a)
        title, md = AI.firecrawl(u)
        txt, m = AI.gemini_task("Resuma esta pagina em portugues (topicos + conclusao):", md)
        return dict(title="Resumo: " + title[:60], text=txt + "\n\nFonte: " + u, model="Firecrawl + " + m)
    if tid == "dg_dictate":
        txt = AI.deepgram(a)
        return dict(title="Deepgram - ditado", text=txt or "(silencio)", copy=txt or None, model="Deepgram")
    if tid == "dg_file":
        txt = AI.deepgram_file(a)
        return dict(title="Deepgram - " + os.path.basename(a), text=txt[:4000] or "(sem fala)", copy=txt or None, model="Deepgram")
    if tid == "hunter_domain":
        return dict(title="Hunter.io - dominio", text=AI.hunter(re.sub(r"\S+@", "", a)), model="Hunter.io")
    if tid == "hunter_verify":
        if not AI.EMAIL_RE.search(a or ""):
            raise RuntimeError("copie um e-mail primeiro")
        return dict(title="Hunter.io - verificacao", text=AI.hunter(a), model="Hunter.io")
    if tid == "hunter_find":
        dom, first, last = arg
        return dict(title="Hunter.io - busca", text=AI.hunter_finder(dom, first, last), model="Hunter.io")
    if tid in ("cl_clip", "cl_shot", "cl_file"):
        if not a or not os.path.isfile(a):
            raise RuntimeError("nada para enviar (copie uma imagem/arquivo)")
        url = AI.cloudinary_upload(a)
        if not url:
            raise RuntimeError("Cloudinary nao devolveu link")
        return dict(title="Cloudinary", text="Link copiado: " + url, copy=url, model="Cloudinary")
    if tid == "shodan_lookup":
        if not a:
            raise RuntimeError("copie um IP ou dominio")
        return dict(title="Shodan", text=AI.shodan(a), model="Shodan")
    if tid == "shodan_myip":
        return dict(title="Shodan - meu IP", text=AI.shodan_myip(), model="Shodan")
    raise RuntimeError("ferramenta desconhecida: %s" % tid)


def _url(a):
    m = re.search(r"https?://\S+", a or "")
    if not m:
        d = AI.DOMAIN_RE.search(a or "")
        if d:
            return "https://" + d.group(1)
        raise RuntimeError("copie uma URL primeiro")
    return m.group(0).rstrip(").,;\"'")


# ---------------------------------------------------------------- acoes de PC (allowlist)
def _exists(p):
    return p and os.path.exists(p)


LOCAL = os.environ.get("LOCALAPPDATA", os.path.join(HOME, "AppData", "Local"))
APPS = {
    "notepad": (["notepad.exe"], ["notepad.exe"]),
    "calculadora": (["calc.exe"], ["CalculatorApp.exe", "Calculator.exe"]),
    "explorer": (["explorer.exe"], []),
    "paint": (["mspaint.exe"], ["mspaint.exe"]),
    "cmd": (["cmd.exe"], []),
    "powershell": (["powershell.exe"], []),
    "terminal": (["wt.exe"], ["WindowsTerminal.exe"]),
    "gerenciador de tarefas": (["taskmgr.exe"], ["Taskmgr.exe"]),
    "configuracoes": (["explorer.exe", "ms-settings:"], ["SystemSettings.exe"]),
    "opera": ([os.path.join(LOCAL, r"Programs\Opera GX\opera.exe")], ["opera.exe"]),
    "edge": (["msedge.exe"], ["msedge.exe"]),
    "discord": ([os.path.join(LOCAL, r"Discord\Update.exe"), "--processStart", "Discord.exe"], ["Discord.exe"]),
    "steam": ([r"C:\Program Files (x86)\Steam\steam.exe"], ["steam.exe"]),
    "vscode": ([os.path.join(LOCAL, r"Programs\Microsoft VS Code\Code.exe")], ["Code.exe"]),
    "everything": ([r"C:\Program Files\Everything\Everything.exe"], ["Everything.exe"]),
    "powertoys": ([os.path.join(LOCAL, r"PowerToys\PowerToys.exe")], ["PowerToys.exe"]),
}
APP_ALIAS = {"bloco de notas": "notepad", "bloco": "notepad", "notas do windows": "notepad", "calc": "calculadora",
             "explorador": "explorer", "explorador de arquivos": "explorer", "arquivos": "explorer", "prompt": "cmd",
             "task manager": "gerenciador de tarefas", "gerenciador": "gerenciador de tarefas", "settings": "configuracoes",
             "configuracao": "configuracoes", "navegador": "opera", "opera gx": "opera", "code": "vscode",
             "vs code": "vscode", "visual studio code": "vscode",
             "zap": "whatsapp", "wpp": "whatsapp", "whats": "whatsapp", "zapzap": "whatsapp"}
# Processos que nunca fecho (sistema, bancos de dados, o proprio app)
PROTECTED = {"csrss.exe", "lsass.exe", "winlogon.exe", "services.exe", "smss.exe", "svchost.exe", "wininit.exe",
             "dwm.exe", "explorer.exe", "system", "registry", "postgres.exe",
             "python.exe", "pythonw.exe", "node.exe", "grok bot.exe", "msmpeng.exe"}
FOLDERS = {"downloads": os.path.join(HOME, "Downloads"), "desktop": os.path.join(HOME, "Desktop"),
           "area de trabalho": os.path.join(HOME, "Desktop"), "documentos": os.path.join(HOME, "Documents"),
           "imagens": os.path.join(HOME, "Pictures"), "musicas": os.path.join(HOME, "Music"),
           "videos": os.path.join(HOME, "Videos"), "postit": C.DIR,
           "prints": PRINTS, "usuario": HOME}
DANGER_PATHS = [r"c:\windows", r"c:\program files", r"c:\programdata", C.DIR.lower()]


def _norm(s):
    import unicodedata
    s = unicodedata.normalize("NFKD", str(s or "")).encode("ascii", "ignore").decode().lower().strip()
    return re.sub(r"\s+", " ", re.sub(r"^(o|a|os|as)\s+", "", s))


def start_menu_apps():
    out = {}
    for base in (os.path.join(os.environ.get("APPDATA", ""), r"Microsoft\Windows\Start Menu\Programs"),
                 r"C:\ProgramData\Microsoft\Windows\Start Menu\Programs"):
        for p in glob.glob(os.path.join(base, "**", "*.lnk"), recursive=True):
            n = _norm(os.path.splitext(os.path.basename(p))[0])
            if "uninstall" in n or "desinstal" in n:
                continue
            out.setdefault(n, p)
    return out


_SM = {"at": 0, "d": {}}


def _sm():
    if time.time() - _SM["at"] > 600:
        _SM["d"], _SM["at"] = start_menu_apps(), time.time()
    return _SM["d"]


def find_app(name):
    n = _norm(name)
    n = APP_ALIAS.get(n, n)
    if n in APPS:
        return ("app", n)
    sm = _sm()
    if n in sm:
        return ("lnk", sm[n])
    cands = [k for k in sm if n and (k.startswith(n) or n in k)]
    if cands:
        return ("lnk", sm[sorted(cands, key=len)[0]])
    return None


def open_app(name):
    f = find_app(name)
    if not f and APP_ALIAS.get(_norm(name), _norm(name)) == "whatsapp":
        try:
            os.startfile("whatsapp:")          # app da Store registra o protocolo
            return "Abri WhatsApp"
        except OSError:
            return open_url("https://web.whatsapp.com")
    if not f:
        raise RuntimeError("nao achei o app '%s' (nem no Menu Iniciar)" % name)
    if f[0] == "app":
        cmd = APPS[f[1]][0]
        if os.path.isabs(cmd[0]) and not os.path.exists(cmd[0]):
            raise RuntimeError("%s nao esta instalado neste caminho" % f[1])
        subprocess.Popen(cmd, creationflags=0)
        return "Abri %s" % f[1]
    os.startfile(f[1])
    return "Abri %s" % os.path.splitext(os.path.basename(f[1]))[0]


def _procs_named(names):
    import psutil
    low = {x.lower() for x in names}
    return [p for p in psutil.process_iter(["name"]) if (p.info["name"] or "").lower() in low]


LOL_IMAGES = ["league of legends.exe"]


def lol_running():
    try:
        return bool(_procs_named(LOL_IMAGES))
    except Exception:
        return False


def is_lol_name(name):
    n = APP_ALIAS.get(_norm(name), _norm(name))
    return n == "riot" or "league" in n or n in ("lol", "lolzinho")


def close_app(name, force_unknown=False):
    """Fecha com WM_CLOSE (taskkill sem /f). Apps fora da lista exigem confirmacao (force_unknown)."""
    n = APP_ALIAS.get(_norm(name), _norm(name))
    if is_lol_name(name) and not force_unknown and lol_running():
        return None    # partida de LoL aberta: sempre pede confirmacao
    if n in APPS and APPS[n][1]:
        images = APPS[n][1]
    else:
        if not force_unknown:
            return None    # pede confirmacao
        img = n if n.endswith(".exe") else n + ".exe"
        images = [img]
    for im in images:
        if im.lower() in PROTECTED:
            raise RuntimeError("%s e protegido (sistema/servidor) - nao fecho" % im)
    ps = _procs_named(images)
    if not ps:
        return "%s nao esta aberto" % name
    for im in {p.info["name"] for p in ps}:
        subprocess.run(["taskkill", "/im", im], capture_output=True, creationflags=CREATE_NO_WINDOW, timeout=10)
    time.sleep(1.5)
    left = [p for p in _procs_named(images) if p.is_running()]
    if left and force_unknown:
        for p in left:
            try:
                p.terminate()
            except Exception:
                pass
    return "Fechei %s" % name if not left or force_unknown else "Pedi para fechar %s (pode estar perguntando se salva)" % name


def open_folder(name):
    n = _norm(name)
    p = FOLDERS.get(n) or (name if os.path.isdir(os.path.expandvars(name)) else None)
    if not p:
        raise RuntimeError("pasta '%s' nao encontrada" % name)
    os.makedirs(p, exist_ok=True) if n == "prints" else None
    subprocess.Popen(["explorer.exe", os.path.expandvars(p)])
    return "Abri a pasta %s" % p


def open_url(url):
    u = url.strip()
    if not re.match(r"^https?://", u):
        if re.match(r"^[\w-]+(\.[\w-]+)+(/\S*)?$", u):
            u = "https://" + u
        else:
            raise RuntimeError("URL invalida")
    webbrowser.open(u)
    return "Abri " + u


VK_VOL = {"up": 0xAF, "down": 0xAE, "mute": 0xAD}
VK_MEDIA = {"play_pause": 0xB3, "play": 0xB3, "pause": 0xB3, "next": 0xB0, "prev": 0xB1, "stop": 0xB2}


def volume(direction, steps=5):
    vk = VK_VOL.get(direction)
    if not vk:
        raise RuntimeError("volume: use up/down/mute")
    for _ in range(1 if direction == "mute" else max(1, min(int(steps or 5), 50))):
        C.tap(vk)
        time.sleep(0.02)
    return {"up": "Volume +", "down": "Volume -", "mute": "Mudo alternado"}[direction]


def media(cmd):
    vk = VK_MEDIA.get(cmd)
    if not vk:
        raise RuntimeError("midia: play_pause/next/prev/stop")
    C.tap(vk)
    return "Midia: " + cmd


def screenshot():
    from PIL import ImageGrab
    os.makedirs(PRINTS, exist_ok=True)
    p = os.path.join(PRINTS, time.strftime("print-%Y%m%d-%H%M%S.png"))
    ImageGrab.grab(all_screens=True).save(p)
    return p


def lock():
    C.u32.LockWorkStation()
    return "Tela bloqueada"


# Pastas que nunca vao inteiras pra Lixeira (o conteudo delas pode)
DANGER_EXACT = {os.path.normcase(p) for p in [HOME, r"C:\Users", os.path.dirname(HOME)] +
                [os.path.join(HOME, d) for d in ("Desktop", "Documents", "Downloads", "Pictures", "Music", "Videos",
                                                 "AppData", "OneDrive")]}


def safe_delete(path):
    p = os.path.abspath(os.path.expandvars(os.path.expanduser(path)))
    lp = p.lower()
    if os.path.normcase(p.rstrip("\\")) in DANGER_EXACT:
        raise RuntimeError("pasta pessoal inteira - nao apago (escolha um arquivo/subpasta)")
    if any(lp == d or lp.startswith(d + "\\") for d in DANGER_PATHS) or len(lp) <= 3:
        raise RuntimeError("caminho protegido - nao apago")
    if not os.path.exists(p):
        raise RuntimeError("nao existe: " + p)
    ps = ("Add-Type -AssemblyName Microsoft.VisualBasic; $p=$env:POSTIT_DEL; if (Test-Path -LiteralPath $p -PathType Container) "
          "{[Microsoft.VisualBasic.FileIO.FileSystem]::DeleteDirectory($p,'OnlyErrorDialogs','SendToRecycleBin')} else "
          "{[Microsoft.VisualBasic.FileIO.FileSystem]::DeleteFile($p,'OnlyErrorDialogs','SendToRecycleBin')}")
    env = dict(os.environ, POSTIT_DEL=p)
    r = subprocess.run(["powershell", "-NoProfile", "-Command", ps], env=env, capture_output=True, text=True,
                       creationflags=CREATE_NO_WINDOW, timeout=60)
    if r.returncode:
        raise RuntimeError("falhou ao mover para a Lixeira")
    return "Movido para a Lixeira: " + p


def power(kind):
    flag = {"shutdown": "/s", "restart": "/r"}.get(kind)
    if not flag:
        raise RuntimeError("use shutdown/restart")
    subprocess.run(["shutdown", flag, "/t", "60"], creationflags=CREATE_NO_WINDOW)
    return "%s em 60 s (diga 'cancelar desligamento' para abortar)" % ("Desligando" if kind == "shutdown" else "Reiniciando")


def cancel_power():
    subprocess.run(["shutdown", "/a"], creationflags=CREATE_NO_WINDOW)
    return "Desligamento cancelado"


def winget_install(pkg):
    if not re.match(r"^[\w.+-]{2,80}$", pkg or ""):
        raise RuntimeError("id de pacote invalido")
    subprocess.Popen(["cmd", "/c", "start", "winget", "install", "--id", pkg, "-e", "--accept-package-agreements",
                      "--accept-source-agreements"])
    return "Instalacao de %s iniciada numa janela do winget" % pkg


_FX = {"dolar": "USD", "usd": "USD", "euro": "EUR", "eur": "EUR", "bitcoin": "BTC", "btc": "BTC", "libra": "GBP",
       "gbp": "GBP", "iene": "JPY", "ethereum": "ETH", "eth": "ETH", "peso": "ARS", "dolar canadense": "CAD"}
_FX_NAMES = {"USD": "Dolar", "EUR": "Euro", "BTC": "Bitcoin", "GBP": "Libra", "JPY": "Iene", "ETH": "Ethereum",
             "ARS": "Peso argentino", "CAD": "Dolar canadense"}
_fx_cache = {}


def currency(coin="USD"):
    """Cotacao em R$ pela AwesomeAPI (gratis, sem chave, ~100 ms). Cache de 60 s."""
    code = _FX.get(_norm(coin), str(coin or "USD").upper()[:5])
    if not re.match(r"^[A-Z]{3,5}$", code):
        raise RuntimeError("moeda invalida")
    hit = _fx_cache.get(code)
    if hit and time.time() - hit[0] < 60:
        return hit[1]
    import urllib.request
    req = urllib.request.Request("https://economia.awesomeapi.com.br/json/last/%s-BRL" % code,
                                 headers={"User-Agent": "PostitIA/1.0"})
    with urllib.request.urlopen(req, timeout=6) as r:
        d = json.loads(r.read(8192).decode("utf-8"))
    q = d.get(code + "BRL")
    if not q:
        raise RuntimeError("cotacao de %s indisponivel" % code)
    bid, pct = float(q.get("bid") or 0), float(q.get("pctChange") or 0)
    fmt = ("%.2f" % bid) if bid >= 1 else ("%.4f" % bid)
    txt = "%s: R$ %s (%s%.2f%% hoje, %s)" % (_FX_NAMES.get(code, code), fmt.replace(".", ","), "+" if pct >= 0 else "",
                                             pct, (q.get("create_date") or "")[11:16])
    _fx_cache[code] = (time.time(), txt)
    return txt


# Acoes que o chat pode pedir. risky=True -> confirmacao no chat antes de rodar.
PC_ACTIONS = {
    "open_app": ("abre um app: args {name}", False),
    "close_app": ("fecha um app pelo nome (normal: notepad, calculadora, opera, discord, steam, vscode...): args {name}", False),
    "kill_process": ("forca fechar processo desconhecido: args {name}", True),
    "open_folder": ("abre pasta: args {name} (downloads, desktop, documentos, imagens, musicas, videos, prints) ou caminho", False),
    "open_url": ("abre site no navegador: args {url}", False),
    "volume": ("volume: args {direction: up|down|mute, steps}", False),
    "media": ("controle de midia do Windows: args {cmd: play_pause|next|prev|stop}", False),
    "deezer": ("Deezer dentro do Post-it: args {cmd: open|hide|play|pause|next|prev|unload|ram}", False),
    "screenshot": ("tira print da tela e anexa no chat: args {}", False),
    "lock": ("bloqueia a tela: args {}", False),
    "sysinfo": ("CPU/RAM/disco/processos que mais usam RAM: args {}", False),
    "currency": ("cotacao em reais (rapida, sem IA): args {coin: USD|EUR|BTC|GBP|ETH|...}", False),
    "timer": ("cria timer com alerta sonoro: args {minutes, label}", False),
    "alarm": ("alarme num horario: args {time: 'HH:MM', label}", False),
    "note": ("salva nota rapida: args {text}", False),
    "copy": ("copia texto para o clipboard: args {text}", False),
    "web_search": ("pesquisa simples na web (Tavily, depois Exa): args {query}", False),
    "read_url": ("le uma pagina (Firecrawl) e resume: args {url}", False),
    "tool": ("roda uma ferramenta de API: args {id, input}. ids: " + ", ".join(t[0] for t in TOOLS), False),
    "clicker": ("auto clicker: args {cmd: start|stop}", False),
    "macro": ("roda macro gravada: args {name}", False),
    "delete": ("manda arquivo/pasta para a Lixeira: args {path}", True),
    "shutdown": ("desliga o PC em 60 s: args {}", True),
    "restart": ("reinicia o PC em 60 s: args {}", True),
    "cancel_shutdown": ("cancela desligamento: args {}", False),
    "install": ("instala programa via winget: args {id}", True),
    "empty_recycle": ("esvazia a Lixeira: args {}", True),
    "queue": ("abre a fila de tarefas (timers, alarmes, macros, aprovacoes): args {}", False),
}


def system_prompt():
    acts = "\n".join("- %s: %s%s" % (k, v[0], " [PEDE CONFIRMACAO]" if v[1] else "") for k, v in PC_ACTIONS.items())
    tools = "\n".join("  - %s (%s): %s" % (t[0], t[1], t[2]) for t in TOOLS)
    return (
        "Voce e o assistente do Post-it IA, dentro do PC Windows do usuario. Fale portugues do Brasil, "
        "curto, simpatico e sem palavrao. Voce entende o pedido e pode agir no PC SOMENTE pelas acoes abaixo.\n"
        "Responda SEMPRE em JSON: {\"reply\": \"texto para o usuario\", \"actions\": [{\"action\": \"nome\", \"args\": {...}}]}. "
        "Sem acao: actions = []. Nunca invente acoes fora da lista; editar registro do Windows nao e permitido. "
        "Para perguntas que precisam de informacao atual use web_search. Se o pedido for ambiguo ou arriscado, pergunte antes.\n"
        "Acoes:\n" + acts + "\nFerramentas (action tool):\n" + tools)


# ---------------------------------------------------------------- atalho local (sem IA) para pedidos comuns
_FAST = [
    (r"^(abr[ae]|abrir|abre o|abre a|inicia|iniciar|executa)\s+(?:o |a )?(.+)$", lambda m: _open_any(m.group(2))),
    (r"^(fecha|fechar|feche|encerra)\s+(?:o |a )?(.+)$", lambda m: [("close_app", {"name": m.group(2)})]),
    (r"^(quanto (ta|esta|custa|vale)|cotacao|preco|valor)\s+(?:(?:d[oa]s?|o|a|um|uma)\s+)?(dolar canadense|dolar|euro|bitcoin|btc|libra|ethereum|eth|iene|peso)\b",
     lambda m: [("currency", {"coin": m.group(3)})]),
    (r"^(dolar canadense|dolar|euro|bitcoin|btc|libra|ethereum)( hoje| agora)?$", lambda m: [("currency", {"coin": m.group(1)})]),
    (r"^(toca|tocar|toque|play|bota|solta|poe)\b.*(deezer|musica|som|aquela|uma ai)?", lambda m: [("deezer", {"cmd": "play"})]),
    (r"^(pausa|pausar|pause)$", lambda m: [("deezer", {"cmd": "pause"})]),
    (r"^(pausa|pausar|pause|para)\b.*(musica|deezer|som)", lambda m: [("deezer", {"cmd": "pause"})]),
    (r"^(proxima|pula|pular|next)\b", lambda m: [("deezer", {"cmd": "next"})]),
    (r"^(anterior|volta a musica|voltar musica|prev)\b", lambda m: [("deezer", {"cmd": "prev"})]),
    (r"^(aumenta|sobe|aumentar)\s+(o )?volume|^volume\s*(\+|mais|up)", lambda m: [("volume", {"direction": "up", "steps": 5})]),
    (r"^(abaixa|diminui|baixa|diminuir)\s+(o )?volume|^volume\s*(-|menos|down)", lambda m: [("volume", {"direction": "down", "steps": 5})]),
    (r"^(muta|mutar|mudo|silencia)", lambda m: [("volume", {"direction": "mute"})]),
    (r"^(tira |tirar |faz |fazer )?(um )?(print|captura de tela|screenshot)", lambda m: [("screenshot", {})]),
    (r"^bloque(ia|ar|ie)\s+(o pc|a tela|tela|pc)", lambda m: [("lock", {})]),
    (r"^(ram|memoria|cpu|status do pc|como esta o pc|uso do pc)\b", lambda m: [("sysinfo", {})]),
    (r"^(timer|temporizador|cronometro)\s+(?:de\s+)?(\d+)\s*(min|minutos?|m|s|seg|segundos?)?\s*(.*)$",
     lambda m: [("timer", {"minutes": int(m.group(2)) / (60.0 if (m.group(3) or "m").startswith("s") else 1.0),
                           "label": m.group(4) or "Timer"})]),
    (r"^(alarme|me acorda|me avisa)\s+(?:as\s+|para\s+)?(\d{1,2})[:h](\d{2})?\s*(.*)$",
     lambda m: [("alarm", {"time": "%02d:%02d" % (int(m.group(2)), int(m.group(3) or 0)), "label": m.group(4) or "Alarme"})]),
    (r"^(pesquisa|pesquise|pesquisar|busca|busque|procura|procure|google)\s+(.+)$", lambda m: [("web_search", {"query": m.group(2)})]),
    (r"^(anota|anotar|nota:?)\s+(.+)$", lambda m: [("note", {"text": m.group(2)})]),
    (r"^cancela(r)? (o )?desligamento", lambda m: [("cancel_shutdown", {})]),
    (r"^(mostra|abre|abrir)\s+(o )?deezer|^deezer$", lambda m: [("deezer", {"cmd": "open"})]),
    (r"^(esconde|oculta|fecha o player)\s+(o )?deezer", lambda m: [("deezer", {"cmd": "hide"})]),
    (r"^((abre|abrir|mostra|ver) (a )?)?(fila|fila de tarefas|minha fila|tarefas pendentes)$", lambda m: [("queue", {})]),
    (r"^(meu ip|qual (e )?meu ip)", lambda m: [("tool", {"id": "shodan_myip", "input": ""})]),
    (r"^(para|parar|desliga)\s+(o )?(auto ?clicker|clicker|macro)s?", lambda m: [("clicker", {"cmd": "stop"})]),
]


def _open_any(target):
    t = _norm(target)
    if t in ("deezer", "o deezer", "musica"):
        return [("deezer", {"cmd": "open"})]
    if re.search(r"^(https?://|www\.)|\.(com|br|net|org|dev|io|gg|tv)(/|$)", t) and " " not in t.strip():
        return [("open_url", {"url": target.strip()})]
    if t.startswith("pasta ") or t in FOLDERS:
        return [("open_folder", {"name": re.sub(r"^pasta\s+(de\s+|do\s+|da\s+)?", "", t)})]
    if find_app(t) or APP_ALIAS.get(t) == "whatsapp":
        return [("open_app", {"name": t})]
    return None


_SPLIT = re.compile(r"\s*;\s*|\s*,?\s+e\s+(?:depois\s+|tambem\s+|tamb\u00e9m\s+)?|\s*,\s*(?:depois|e)\s+", re.I)


def fast_parse(text):
    """Pedidos diretos sem gastar IA; aceita varios passos ("abre o chrome e toca musica"). -> [(acao, args)] ou None.
    Um passo sem verbo herda o verbo do anterior ("fecha o chrome e o discord")."""
    parts = [p for p in _SPLIT.split(str(text or "").strip()) if p and p.strip()]
    if 1 < len(parts) <= 4:
        out, verb = [], ""
        for p in parts:
            r = _fast_one(p)
            if not r and verb:
                r = _fast_one(verb + " " + p)
            if not r:
                out = None
                break
            if r[0][0] in ("web_search", "note"):   # consomem o resto da frase: nao divide
                out = None
                break
            verb = p.split()[0]
            out.extend(r)
        if out:
            return out
    return _fast_one(text)


def _fast_one(text):
    t = _norm(text).rstrip(".!?")
    for rx, fn in _FAST:
        m = re.match(rx, t)
        if m:
            try:
                r = fn(m)
            except Exception:
                r = None
            if r:
                orig = " ".join(str(text).split()[1:]).rstrip(".!?")
                for name, args in r:
                    if name == "web_search" and orig:
                        args["query"] = orig
                    if name == "note" and orig:
                        args["text"] = orig
                return r
    return None
