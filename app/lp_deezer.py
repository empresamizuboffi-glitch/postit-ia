# -*- coding: utf-8 -*-
"""Deezer embutido no Post-it via WebView2 (pywebview), em processo separado.

Nao bloqueia o Tk. Login fica no perfil persistente. Descarregar a janela
(unload) PARA a musica; por isso unload_min=0 (padrao) so esconde e segue
o audio. O integrador pode passar unload_min>0 (o lp_core sugere 20).

Uso (processo pai, thread do Tk ou qualquer outra):
    from lp_deezer import DeezerHost, match_intent
    dz = DeezerHost(data_dir=os.path.dirname(__file__), unload_min=0)
    dz.show(); dz.play(); dz.next_track(); dz.hide(); print(dz.ram_mb()); dz.quit()
    dz.handle_chat("toca deezer")  # -> dict ou None

Standalone:  python lp_deezer.py            # abre e espera
             python lp_deezer.py --smoke    # abre, mede RAM, fecha
"""
from __future__ import annotations

import argparse
import json
import os
import re
import secrets
import socket
import struct
import subprocess
import sys
import threading
import time
import unicodedata

IS_WIN = os.name == "nt"
DEFAULT_URL = "https://www.deezer.com/br/"
DEFAULT_WIDTH = 400
DEFAULT_HEIGHT = 640
DEFAULT_UNLOAD_MIN = 0  # 0 = nao descarrega (audio continua)
IPC_TIMEOUT = 8.0
START_TIMEOUT = 35.0
PROFILE_DIRNAME = "deezer-webview"
DEEZER_DESKTOP_EXE = os.path.expandvars(
    r"%LOCALAPPDATA%\Programs\deezer-desktop\Deezer.exe"
)

# Media keys (fallback se o JS da pagina falhar)
VK_MEDIA_NEXT_TRACK = 0xB0
VK_MEDIA_PREV_TRACK = 0xB1
VK_MEDIA_STOP = 0xB2
VK_MEDIA_PLAY_PAUSE = 0xB3
KEYEVENTF_EXTENDEDKEY = 0x0001
KEYEVENTF_KEYUP = 0x0002

# WebView2 Runtime (Evergreen)
_WV2_GUID = "{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"
_WV2_REG = [
    (r"SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients\\" + _WV2_GUID, True),
    (r"SOFTWARE\Microsoft\EdgeUpdate\Clients\\" + _WV2_GUID, True),
    (r"SOFTWARE\Microsoft\EdgeUpdate\Clients\\" + _WV2_GUID, False),
    (r"SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients\\" + _WV2_GUID, False),
]

# ---------------------------------------------------------------- paths / vendor
def default_data_dir(explicit=None):
    if explicit:
        return os.path.abspath(explicit)
    env = os.environ.get("POSTIT_DATA_DIR") or os.environ.get("POSTIT_PLUS_DIR")
    if env:
        return os.path.abspath(env)
    here = os.path.dirname(os.path.abspath(__file__))
    for cand in (here, os.path.join(here, "..")):
        cand = os.path.abspath(cand)
        if os.path.isfile(os.path.join(cand, "postit_hud.py")):
            return cand
    return here


def vendor_dirs(data_dir=None):
    here = os.path.dirname(os.path.abspath(__file__))
    out = []
    for cand in (
        os.path.join(default_data_dir(data_dir), "vendor"),
        os.path.join(here, "vendor"),
    ):
        cand = os.path.abspath(cand)
        if os.path.isdir(cand) and cand not in out:
            out.append(cand)
    return out


def ensure_vendor_on_path(data_dir=None):
    """Coloca o vendor do Post-it no sys.path (pywebview, etc.)."""
    for d in vendor_dirs(data_dir):
        if d not in sys.path:
            sys.path.insert(0, d)
    return vendor_dirs(data_dir)


def profile_dir(data_dir=None):
    d = os.path.join(default_data_dir(data_dir), PROFILE_DIRNAME)
    os.makedirs(d, exist_ok=True)
    return d


# ---------------------------------------------------------------- deteccao
def webview2_info():
    """{installed, version, location} — so consulta; nao instala nada."""
    info = {"installed": False, "version": None, "location": None}
    if not IS_WIN:
        return info
    try:
        import winreg
    except ImportError:
        return info
    for key, hk_lm in _WV2_REG:
        root = winreg.HKEY_LOCAL_MACHINE if hk_lm else winreg.HKEY_CURRENT_USER
        try:
            with winreg.OpenKey(root, key) as k:
                ver, _ = winreg.QueryValueEx(k, "pv")
                loc = None
                try:
                    loc, _ = winreg.QueryValueEx(k, "location")
                except OSError:
                    pass
                if ver and ver not in ("0.0.0.0", "0"):
                    info.update(installed=True, version=str(ver), location=loc)
                    return info
        except OSError:
            continue
    # pasta padrao, se o registro falhar
    pf86 = os.environ.get("ProgramFiles(x86)") or r"C:\Program Files (x86)"
    folder = os.path.join(pf86, "Microsoft", "EdgeWebView", "Application")
    if os.path.isdir(folder):
        vers = [n for n in os.listdir(folder) if n[0].isdigit()]
        if vers:
            info.update(installed=True, version=sorted(vers)[-1], location=folder)
    return info


def pywebview_info(data_dir=None):
    ensure_vendor_on_path(data_dir)
    try:
        import webview  # noqa: WPS433
        return {
            "available": True,
            "version": getattr(webview, "__version__", "?"),
            "file": getattr(webview, "__file__", None),
        }
    except Exception as e:
        return {"available": False, "version": None, "file": None,
                "error": "%s: %s" % (type(e).__name__, e)}


def deezer_desktop_info():
    """App oficial (Electron). Nao inicia o processo."""
    exe = DEEZER_DESKTOP_EXE
    installed = os.path.isfile(exe)
    running = []
    if IS_WIN:
        for name, pid, mb in _processes_named(("Deezer", "deezer-desktop")):
            running.append({"name": name, "pid": pid, "ram_mb": mb})
    return {
        "installed": installed,
        "exe": exe if installed else None,
        "running": running,
        "ram_mb": round(sum(p["ram_mb"] for p in running), 1) if running else 0.0,
    }


def available(data_dir=None):
    wv2 = webview2_info()
    pwv = pywebview_info(data_dir)
    return bool(wv2.get("installed") and pwv.get("available")), {"webview2": wv2, "pywebview": pwv}


# ---------------------------------------------------------------- JS do player
_JS_CTRL = r"""
(function(action){
  function q(sels){
    for (var i=0;i<sels.length;i++){
      var el=document.querySelector(sels[i]);
      if(el) return el;
    }
    return null;
  }
  function click(sels){
    var el=q(sels);
    if(!el) return null;
    el.click();
    return 'click';
  }
  var playSels=[
    'button[data-testid="play_button_play"]',
    'button[aria-label="Play"]','button[aria-label="Reproduzir"]',
    'button[aria-label="Lire"]','button[aria-label="Reproducir"]',
    '[data-testid="play_button_play"]'
  ];
  var pauseSels=[
    'button[data-testid="play_button_pause"]',
    'button[aria-label="Pause"]','button[aria-label="Pausar"]',
    'button[aria-label="Pause"]','[data-testid="play_button_pause"]'
  ];
  var nextSels=[
    'button[data-testid="next_song_button"]','button[data-testid="next_button"]',
    'button[aria-label="Next"]','button[aria-label="Próxima"]',
    'button[aria-label="Proxima"]','button[aria-label="Avançar"]',
    'button[aria-label="Next track"]','button[aria-label="Suivant"]'
  ];
  var prevSels=[
    'button[data-testid="previous_song_button"]','button[data-testid="prev_button"]',
    'button[aria-label="Previous"]','button[aria-label="Anterior"]',
    'button[aria-label="Previous track"]','button[aria-label="Précédent"]'
  ];
  try{
    if(window.dzPlayer && dzPlayer.control){
      var playing=false;
      try{ playing=!!dzPlayer.isPlaying(); }catch(e0){}
      if(action==='status') return playing ? 'playing' : 'paused';
      if(action==='play'){ if(!playing){ try{ dzPlayer.control.play(); }catch(e1){ dzPlayer.control.togglePause(); } } return 'dz:play'; }
      if(action==='pause'){ if(playing){ try{ dzPlayer.control.pause(); }catch(e2){ dzPlayer.control.togglePause(); } } return 'dz:pause'; }
      if(action==='toggle' || action==='play_pause'){ dzPlayer.control.togglePause(); return 'dz:toggle'; }
      if(action==='next'){ dzPlayer.control.nextSong(); return 'dz:next'; }
      if(action==='prev'){ dzPlayer.control.prevSong(); return 'dz:prev'; }
    }
  }catch(e3){}
  if(action==='status'){
    if(q(pauseSels)) return 'playing';
    if(q(playSels)) return 'paused';
    return 'unknown';
  }
  if(action==='play'){
    if(q(pauseSels) && !q(playSels)) return 'already';
    return click(playSels) || 'noplayer';
  }
  if(action==='pause'){
    if(q(playSels) && !q(pauseSels)) return 'already';
    return click(pauseSels) || 'noplayer';
  }
  if(action==='toggle' || action==='play_pause'){
    return click(pauseSels) || click(playSels) || 'noplayer';
  }
  if(action==='next') return click(nextSels) || 'noplayer';
  if(action==='prev') return click(prevSels) || 'noplayer';
  return 'unknown_action';
})
"""


def js_for(action):
    """Expressao JS que o pywebview.evaluate_js consegue devolver como string."""
    act = json.dumps(action)
    # IIFE ja definida; so aplica o argumento e devolve string.
    return "String((%s)(%s) || '')" % (_JS_CTRL.strip(), act)


# ---------------------------------------------------------------- intents do chat
# Frases ancoradas em deezer/musica/faixa/player para nao roubar "pausa"/"play" soltos.
_INTENT_PATTERNS = [
    ("quit", r"\b(fecha|fechar|encerra|encerrar|sai|sair|desliga|desligar|mata|matar)\b.*\bdeezer\b"),
    ("quit", r"\bdeezer\b.*\b(fecha|fechar|encerra|sai|sair|desliga)\b"),
    ("show", r"\b(abre|abrir|mostra|mostrar|exibe|exibir|abre o|abre a)\b.*\bdeezer\b"),
    ("show", r"\bdeezer\b.*\b(abre|abrir|mostra|mostrar)\b"),
    ("hide", r"\b(esconde|esconder|oculta|ocultar|minimiza|minimizar)\b.*\b(deezer|player|musica)\b"),
    ("hide", r"\b(deezer|player)\b.*\b(esconde|ocultar|minimiza)\b"),
    ("toggle", r"\b(alterna|alternar|toggle)\b.*\bdeezer\b"),
    ("next", r"\b(proxima|proximo|proxima|pular|pula|skip|avanca|avancar|next)\b.*\b(musica|faixa|track|som|deezer|cancao|song)\b"),
    ("next", r"\b(musica|faixa|track|deezer)\b.*\b(proxima|proximo|seguinte)\b"),
    ("prev", r"\b(anterior|volta|voltar|previous|prev|antecedente)\b.*\b(musica|faixa|track|som|deezer|cancao|song)\b"),
    ("prev", r"\b(musica|faixa|track|deezer)\b.*\b(anterior|passada)\b"),
    ("pause", r"\b(pausa|pausar|pause|para|parar|interrompe|interrompa)\b.*\b(musica|faixa|track|som|deezer|cancao|player|song)\b"),
    ("pause", r"\b(musica|deezer|player)\b.*\b(pausa|pausar|pause|para)\b"),
    ("play", r"\b(toca|tocar|play|retoma|retomar|continua|continuar|despausa|despausar|reproduz|reproduzir)\b.*\b(deezer|musica|faixa|track|som|cancao|song|player)\b"),
    ("play", r"\bdeezer\b.*\b(toca|tocar|play|retoma|reproduz)\b"),
    ("play", r"^\s*(toca|tocar)\s+deezer\s*$"),
    ("ram", r"\b(ram|memoria|memoria)\b.*\bdeezer\b"),
    ("ram", r"\bdeezer\b.*\b(ram|memoria)\b"),
]


def normalize_intent_text(text):
    s = unicodedata.normalize("NFD", str(text or "").lower())
    s = "".join(c for c in s if unicodedata.category(c) != "Mn")
    s = s.replace("ç", "c")
    s = re.sub(r"[^a-z0-9]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def match_intent(text):
    """Devolve 'play'|'pause'|'next'|'prev'|'show'|'hide'|'toggle'|'quit'|'ram' ou None."""
    s = normalize_intent_text(text)
    if not s:
        return None
    for intent, pat in _INTENT_PATTERNS:
        if re.search(pat, s):
            return intent
    return None


_REPLIES = {
    "play": "Toquei o Deezer. Se pedir login, entra uma vez que fica salvo.",
    "pause": "Pausei a musica.",
    "next": "Passei para a proxima faixa.",
    "prev": "Voltei a faixa anterior.",
    "show": "Abri o painel do Deezer.",
    "hide": "Escondi o painel. A musica continua (se ja estava tocando).",
    "toggle": "Alternei o painel do Deezer.",
    "quit": "Fechei o Deezer (a musica para).",
    "ram": "Uso de RAM do Deezer embutido: {ram} MB.",
}


# ---------------------------------------------------------------- memoria / processos
def _processes_named(names):
    """Lista (name, pid, ram_mb) no Windows, sem psutil."""
    if not IS_WIN:
        return []
    want = {n.lower() for n in names}
    out = []
    for pid, ppid, name, ws in _iter_processes():
        base = name.lower().rsplit(".", 1)[0] if name else ""
        if name.lower() in want or base in want or any(name.lower().startswith(w) for w in want):
            out.append((name, pid, round(ws / (1024 * 1024), 1)))
    return out


def _iter_processes():
    """Gera (pid, ppid, exe_name, working_set_bytes) no Windows."""
    if not IS_WIN:
        return
    import ctypes
    import ctypes.wintypes as wt

    TH32CS_SNAPPROCESS = 0x00000002

    class PROCESSENTRY32W(ctypes.Structure):
        _fields_ = [
            ("dwSize", wt.DWORD),
            ("cntUsage", wt.DWORD),
            ("th32ProcessID", wt.DWORD),
            ("th32DefaultHeapID", ctypes.POINTER(ctypes.c_ulong)),
            ("th32ModuleID", wt.DWORD),
            ("cntThreads", wt.DWORD),
            ("th32ParentProcessID", wt.DWORD),
            ("pcPriClassBase", ctypes.c_long),
            ("dwFlags", wt.DWORD),
            ("szExeFile", wt.WCHAR * 260),
        ]

    class PROCESS_MEMORY_COUNTERS(ctypes.Structure):
        _fields_ = [
            ("cb", wt.DWORD),
            ("PageFaultCount", wt.DWORD),
            ("PeakWorkingSetSize", ctypes.c_size_t),
            ("WorkingSetSize", ctypes.c_size_t),
            ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
            ("QuotaPagedPoolUsage", ctypes.c_size_t),
            ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
            ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
            ("PagefileUsage", ctypes.c_size_t),
            ("PeakPagefileUsage", ctypes.c_size_t),
        ]

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    psapi = ctypes.WinDLL("psapi", use_last_error=True)
    OpenProcess = k32.OpenProcess
    OpenProcess.restype = wt.HANDLE
    OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
    CloseHandle = k32.CloseHandle
    GetProcessMemoryInfo = psapi.GetProcessMemoryInfo
    GetProcessMemoryInfo.argtypes = [wt.HANDLE, ctypes.POINTER(PROCESS_MEMORY_COUNTERS), wt.DWORD]
    GetProcessMemoryInfo.restype = wt.BOOL

    snap = k32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if snap == wt.HANDLE(-1).value or snap is None:
        return
    try:
        pe = PROCESSENTRY32W()
        pe.dwSize = ctypes.sizeof(PROCESSENTRY32W)
        if not k32.Process32FirstW(snap, ctypes.byref(pe)):
            return
        PROCESS_QUERY = 0x0400 | 0x1000 | 0x0010  # QUERY_INFORMATION | QUERY_LIMITED | VM_READ
        while True:
            pid = pe.th32ProcessID
            ppid = pe.th32ParentProcessID
            name = pe.szExeFile
            ws = 0
            h = OpenProcess(PROCESS_QUERY, False, pid)
            if h:
                pmc = PROCESS_MEMORY_COUNTERS()
                pmc.cb = ctypes.sizeof(PROCESS_MEMORY_COUNTERS)
                if GetProcessMemoryInfo(h, ctypes.byref(pmc), pmc.cb):
                    ws = int(pmc.WorkingSetSize)
                CloseHandle(h)
            yield pid, ppid, name, ws
            if not k32.Process32NextW(snap, ctypes.byref(pe)):
                break
    finally:
        k32.CloseHandle(snap)


def ram_mb_for_tree(root_pid):
    """Working set do processo + descendentes (WebView2 inclusive), em MB."""
    if not root_pid:
        return 0.0
    if not IS_WIN:
        # melhor esforco no Linux (testes): so o pid informado
        try:
            rss = 0
            with open("/proc/%d/statm" % int(root_pid), "r") as f:
                rss = int(f.read().split()[1]) * os.sysconf("SC_PAGE_SIZE")
            return round(rss / (1024 * 1024), 1)
        except Exception:
            return 0.0
    rows = list(_iter_processes())
    children = {}
    for pid, ppid, name, ws in rows:
        children.setdefault(ppid, []).append(pid)
    by_pid = {pid: (ppid, name, ws) for pid, ppid, name, ws in rows}
    seen = set()
    stack = [int(root_pid)]
    total = 0
    while stack:
        pid = stack.pop()
        if pid in seen:
            continue
        seen.add(pid)
        if pid in by_pid:
            total += by_pid[pid][2]
        stack.extend(children.get(pid, []))
    return round(total / (1024 * 1024), 1)


def send_media_key(vk):
    """keybd_event VK_MEDIA_* (tecla estendida). Afeta o player de midia em foco no sistema."""
    if not IS_WIN:
        return False
    try:
        import ctypes
        u32 = ctypes.WinDLL("user32", use_last_error=True)
        u32.keybd_event(vk, 0, KEYEVENTF_EXTENDEDKEY, 0)
        u32.keybd_event(vk, 0, KEYEVENTF_EXTENDEDKEY | KEYEVENTF_KEYUP, 0)
        return True
    except Exception:
        return False


# ---------------------------------------------------------------- IPC
def _recv_json_line(sock, timeout):
    sock.settimeout(timeout)
    buf = b""
    while b"\n" not in buf:
        chunk = sock.recv(4096)
        if not chunk:
            break
        buf += chunk
        if len(buf) > 1024 * 1024:
            raise RuntimeError("ipc overflow")
    if not buf:
        raise RuntimeError("ipc vazio")
    return json.loads(buf.split(b"\n", 1)[0].decode("utf-8"))


def _send_cmd(host, port, token, cmd, extra=None, timeout=IPC_TIMEOUT):
    req = {"token": token, "cmd": cmd}
    if extra:
        req.update(extra)
    raw = (json.dumps(req, ensure_ascii=False) + "\n").encode("utf-8")
    with socket.create_connection((host, port), timeout=timeout) as s:
        s.sendall(raw)
        return _recv_json_line(s, timeout)


# ---------------------------------------------------------------- worker (processo filho)
def _worker_main(args):
    ensure_vendor_on_path(os.path.dirname(args.profile))
    try:
        import webview
    except Exception as e:
        _write_port_file(args.port_file, {"error": "pywebview: %s" % e, "port": 0, "pid": os.getpid()})
        return 2

    os.makedirs(args.profile, exist_ok=True)
    os.environ["WEBVIEW2_USER_DATA_FOLDER"] = args.profile

    state = {"window": None, "visible": True, "shutting": False, "server": None}

    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("127.0.0.1", 0))
    srv.listen(8)
    port = srv.getsockname()[1]
    state["server"] = srv
    _write_port_file(args.port_file, {"port": port, "pid": os.getpid(), "ok": True})

    def handle(req):
        if req.get("token") != args.token:
            return {"ok": False, "error": "token"}
        cmd = req.get("cmd")
        w = state["window"]
        if cmd == "ping":
            return {"ok": True, "visible": state["visible"], "pid": os.getpid()}
        if cmd == "quit" or cmd == "destroy":
            state["shutting"] = True
            threading.Thread(target=_shutdown, args=(w, srv), daemon=True).start()
            return {"ok": True}
        if w is None:
            return {"ok": False, "error": "janela ainda nao pronta"}
        if cmd == "show":
            w.show()
            try:
                w.restore()
            except Exception:
                pass
            state["visible"] = True
            return {"ok": True, "visible": True}
        if cmd == "hide":
            w.hide()
            state["visible"] = False
            return {"ok": True, "visible": False}
        if cmd == "toggle":
            if state["visible"]:
                w.hide()
                state["visible"] = False
            else:
                w.show()
                try:
                    w.restore()
                except Exception:
                    pass
                state["visible"] = True
            return {"ok": True, "visible": state["visible"]}
        if cmd == "eval":
            js = req.get("js") or ""
            try:
                val = w.evaluate_js(js)
            except Exception as e:
                return {"ok": False, "error": type(e).__name__ + ": " + str(e)}
            return {"ok": True, "result": val}
        if cmd == "status":
            return {"ok": True, "visible": state["visible"], "pid": os.getpid()}
        return {"ok": False, "error": "cmd desconhecido: %s" % cmd}

    def client_loop(conn):
        try:
            req = _recv_json_line(conn, 15)
            resp = handle(req)
        except Exception as e:
            resp = {"ok": False, "error": type(e).__name__ + ": " + str(e)}
        try:
            conn.sendall((json.dumps(resp, ensure_ascii=False) + "\n").encode("utf-8"))
        except Exception:
            pass
        try:
            conn.close()
        except Exception:
            pass

    def accept_loop():
        srv.settimeout(1.0)
        while not state["shutting"]:
            try:
                conn, _addr = srv.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            threading.Thread(target=client_loop, args=(conn,), daemon=True).start()

    def on_start():
        threading.Thread(target=accept_loop, daemon=True).start()

    def on_closing():
        if state["shutting"]:
            return True
        try:
            state["window"].hide()
        except Exception:
            pass
        state["visible"] = False
        return False  # nao mata o processo; audio segue

    window = webview.create_window(
        title="Deezer",
        url=args.url,
        width=int(args.width),
        height=int(args.height),
        min_size=(320, 480),
        background_color="#121216",
        easy_drag=False,
    )
    state["window"] = window
    try:
        window.events.closing += on_closing
    except Exception:
        pass

    def _shutdown(w, server):
        time.sleep(0.05)
        try:
            if w is not None:
                w.destroy()
        except Exception:
            pass
        try:
            server.close()
        except Exception:
            pass
        # webview.start so sai de verdade com destroy + em ultimo caso os._exit
        time.sleep(0.8)
        os._exit(0)

    ppid = int(getattr(args, "parent_pid", 0) or 0)
    if ppid and IS_WIN:
        def _parent_watch():
            # Post-it morreu/crashou -> worker sai junto (sem orfao de ~400 MB)
            try:
                import ctypes
                k32 = ctypes.WinDLL("kernel32", use_last_error=True)
                k32.OpenProcess.restype = ctypes.c_void_p
                k32.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
                k32.CloseHandle.argtypes = [ctypes.c_void_p]
                h = k32.OpenProcess(0x00100000, False, ppid)   # SYNCHRONIZE
                if h:
                    try:
                        k32.WaitForSingleObject(h, 0xFFFFFFFF)
                    finally:
                        k32.CloseHandle(h)
                state["shutting"] = True
                _shutdown(state["window"], state["server"])
            except Exception:
                pass
        threading.Thread(target=_parent_watch, daemon=True, name="parent-watch").start()

    try:
        webview.start(
            on_start,
            gui="edgechromium" if IS_WIN else None,
            private_mode=False,
            storage_path=args.profile,
            debug=False,
        )
    except TypeError:
        # versoes antigas: storage_path / gui podem nao existir
        webview.start(on_start, private_mode=False, debug=False)
    return 0


def _write_port_file(path, data):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f)
    os.replace(tmp, path)


def _read_json(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


# ---------------------------------------------------------------- API publica
class DeezerHost:
    """Controlo do player embutido. Criacao preguicosa da janela WebView2."""

    def __init__(self, data_dir=None, url=None, width=DEFAULT_WIDTH, height=DEFAULT_HEIGHT,
                 unload_min=DEFAULT_UNLOAD_MIN, auto_watch=True):
        self.data_dir = default_data_dir(data_dir)
        self.url = url or DEFAULT_URL
        self.width = int(width or DEFAULT_WIDTH)
        self.height = int(height or DEFAULT_HEIGHT)
        self.unload_min = float(unload_min or 0)
        self.profile = profile_dir(self.data_dir)
        self._proc = None
        self._port = None
        self._token = None
        self._visible = False
        self._hidden_since = None
        self._last_error = None
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._watch = None
        if auto_watch:
            self._watch = threading.Thread(target=self._watch_loop, daemon=True)
            self._watch.start()

    # -- ciclo de vida
    def running(self):
        p = self._proc
        return bool(p) and (p.poll() is None)

    def _watch_loop(self):
        while not self._stop.wait(5.0):
            try:
                self.tick()
            except Exception:
                pass

    def tick(self, now=None):
        """Descarrega se escondido ha >= unload_min minutos. unload_min=0 nao faz nada."""
        now = time.time() if now is None else now
        with self._lock:
            if not self.running():
                return "idle"
            if not self.unload_min or self.unload_min <= 0:
                return "keep"
            if self._visible or self._hidden_since is None:
                return "visible"
            if (now - self._hidden_since) >= self.unload_min * 60.0:
                self.quit()
                return "unloaded"
            return "waiting"

    def _spawn(self, timeout=START_TIMEOUT):
        ok, detail = available(self.data_dir)
        if not detail["webview2"].get("installed"):
            raise RuntimeError("WebView2 Runtime nao encontrado. Instale o Microsoft Edge WebView2 Runtime.")
        if not detail["pywebview"].get("available"):
            raise RuntimeError(
                "pywebview nao encontrado. Instale no vendor do Post-it: "
                "python -m pip install pywebview --target vendor"
            )
        port_file = os.path.join(self.profile, "ipc_port.json")
        try:
            if os.path.isfile(port_file):
                os.remove(port_file)
        except OSError:
            pass
        self._token = secrets.token_hex(16)
        cmd = [
            sys.executable, "-u", os.path.abspath(__file__),
            "--worker",
            "--profile", self.profile,
            "--url", self.url,
            "--width", str(self.width),
            "--height", str(self.height),
            "--port-file", port_file,
            "--token", self._token,
            "--parent-pid", str(os.getpid()),
        ]
        env = os.environ.copy()
        vend = vendor_dirs(self.data_dir)
        env["PYTHONPATH"] = os.pathsep.join(vend + ([env["PYTHONPATH"]] if env.get("PYTHONPATH") else []))
        env["WEBVIEW2_USER_DATA_FOLDER"] = self.profile
        flags = 0
        if IS_WIN:
            flags = 0x00000200 | 0x08000000  # CREATE_NEW_PROCESS_GROUP | CREATE_NO_WINDOW
        self._proc = subprocess.Popen(
            cmd, env=env, cwd=self.data_dir,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=flags if IS_WIN else 0,
            close_fds=True,
        )
        deadline = time.time() + timeout
        last = None
        while time.time() < deadline:
            if self._proc.poll() is not None:
                raise RuntimeError("processo Deezer saiu cedo (codigo %s)" % self._proc.returncode)
            if os.path.isfile(port_file):
                try:
                    last = _read_json(port_file)
                except Exception:
                    time.sleep(0.1)
                    continue
                if last.get("error"):
                    raise RuntimeError(last["error"])
                if last.get("port"):
                    self._port = int(last["port"])
                    # espera o ping (webview.start ja rodando)
                    err = None
                    for _ in range(int(timeout * 5)):
                        try:
                            r = _send_cmd("127.0.0.1", self._port, self._token, "ping", timeout=1.5)
                            if r.get("ok"):
                                self._visible = bool(r.get("visible", True))
                                if self._visible:
                                    self._hidden_since = None
                                return
                        except Exception as e:
                            err = e
                            time.sleep(0.2)
                    raise RuntimeError("webview nao respondeu ao ping: %s" % err)
            time.sleep(0.15)
        raise RuntimeError("timeout ao abrir o Deezer (WebView2)")

    def _ensure(self):
        if self.running() and self._port and self._token:
            return
        self._spawn()

    def _cmd(self, cmd, extra=None, timeout=IPC_TIMEOUT, ensure=True):
        with self._lock:
            try:
                if ensure:
                    self._ensure()
                elif not (self.running() and self._port and self._token):
                    return {"ok": False, "error": "nao iniciado"}
                r = _send_cmd("127.0.0.1", self._port, self._token, cmd, extra=extra, timeout=timeout)
                if "visible" in r:
                    self._visible = bool(r["visible"])
                    if self._visible:
                        self._hidden_since = None
                    elif self._hidden_since is None:
                        self._hidden_since = time.time()
                self._last_error = None if r.get("ok") else r.get("error")
                return r
            except Exception as e:
                self._last_error = type(e).__name__ + ": " + str(e)
                return {"ok": False, "error": self._last_error}

    def show(self):
        r = self._cmd("show")
        if r.get("ok"):
            self._visible = True
            self._hidden_since = None
        return r

    def hide(self):
        if not self.running():
            return {"ok": True, "visible": False, "skipped": True}
        r = self._cmd("hide", ensure=False)
        if r.get("ok"):
            self._visible = False
            if self._hidden_since is None:
                self._hidden_since = time.time()
        return r

    def toggle(self):
        if not self.running():
            return self.show()
        r = self._cmd("toggle")
        return r

    def quit(self):
        """Destroi o processo (a musica para). Idempotente."""
        with self._lock:
            if self.running() and self._port and self._token:
                try:
                    _send_cmd("127.0.0.1", self._port, self._token, "quit", timeout=2.0)
                except Exception:
                    pass
            p = self._proc
            self._proc = None
            self._port = None
            self._visible = False
            self._hidden_since = None
            if p and p.poll() is None:
                try:
                    p.wait(timeout=3)
                except Exception:
                    try:
                        p.terminate()
                        p.wait(timeout=2)
                    except Exception:
                        try:
                            p.kill()
                        except Exception:
                            pass
            return {"ok": True}

    def close(self):
        return self.quit()

    def ram_mb(self):
        if not self.running():
            return 0.0
        return ram_mb_for_tree(self._proc.pid)

    def status(self):
        ok, detail = available(self.data_dir)
        st = {
            "running": self.running(),
            "visible": self._visible if self.running() else False,
            "pid": self._proc.pid if self.running() else None,
            "ram_mb": self.ram_mb(),
            "profile": self.profile,
            "url": self.url,
            "unload_min": self.unload_min,
            "hidden_for_s": (None if (self._visible or not self._hidden_since)
                             else round(time.time() - self._hidden_since, 1)),
            "ready": ok,
            "webview2": detail["webview2"],
            "pywebview": detail["pywebview"],
            "last_error": self._last_error,
        }
        return st

    def evaluate(self, js):
        return self._cmd("eval", extra={"js": js})

    def _js_action(self, action, media_vk=None):
        """Tenta JS na pagina; se falhar ou devolver noplayer, usa a tecla de midia."""
        if not self.running():
            # play/show: precisa da janela; pause/next/prev: cai no media key
            if action in ("play", "toggle", "play_pause"):
                self.show()
                time.sleep(1.0)
            elif action in ("next", "prev", "pause") and media_vk:
                send_media_key(media_vk)
                return {"ok": True, "via": "media_key", "started": False}
            else:
                self.show()
                time.sleep(1.0)
        r = self.evaluate(js_for(action))
        val = (r.get("result") if r else None)
        if r.get("ok") and val and val not in ("noplayer", "unknown_action", "unknown"):
            return {"ok": True, "via": "js", "result": val}
        if media_vk is not None:
            send_media_key(media_vk)
            return {"ok": True, "via": "media_key", "js": val or r.get("error")}
        return r or {"ok": False, "error": "falhou"}

    def play(self):
        return self._js_action("play", VK_MEDIA_PLAY_PAUSE)

    def pause(self):
        return self._js_action("pause", VK_MEDIA_PLAY_PAUSE)

    def play_pause(self):
        return self._js_action("toggle", VK_MEDIA_PLAY_PAUSE)

    def next_track(self):
        return self._js_action("next", VK_MEDIA_NEXT_TRACK)

    def prev_track(self):
        return self._js_action("prev", VK_MEDIA_PREV_TRACK)

    # alias pedidos pelo brief
    def next(self):  # noqa: A003
        return self.next_track()

    def prev(self):
        return self.prev_track()

    def handle_chat(self, text):
        """Interpreta um recado do chat. None se nao for do Deezer."""
        intent = match_intent(text)
        if not intent:
            return None
        dispatch = {
            "play": self.play,
            "pause": self.pause,
            "next": self.next_track,
            "prev": self.prev_track,
            "show": self.show,
            "hide": self.hide,
            "toggle": self.toggle,
            "quit": self.quit,
            "ram": lambda: {"ok": True, "ram_mb": self.ram_mb()},
        }
        result = dispatch[intent]()
        reply = _REPLIES[intent]
        if intent == "ram":
            reply = reply.format(ram=result.get("ram_mb", self.ram_mb()))
        return {"intent": intent, "ok": bool(result.get("ok", True)), "reply": reply, "result": result}

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self._stop.set()
        self.quit()


# ---------------------------------------------------------------- CLI
def _print_smoke(host, seconds=8):
    info = {
        "webview2": webview2_info(),
        "pywebview": pywebview_info(host.data_dir),
        "deezer_desktop": deezer_desktop_info(),
    }
    print("PRE", json.dumps(info, ensure_ascii=False, indent=1))
    t0 = time.time()
    host.show()
    time.sleep(max(2, seconds))
    st = host.status()
    st["startup_s"] = round(time.time() - t0, 2)
    print("SMOKE", json.dumps(st, ensure_ascii=False, indent=1))
    host.quit()
    time.sleep(0.6)
    print("AFTER_QUIT ram_mb=", host.ram_mb(), "running=", host.running())
    return 0 if st.get("running") or st.get("pid") else 1


def main(argv=None):
    p = argparse.ArgumentParser(description="Deezer embutido (WebView2) para o Post-it")
    p.add_argument("--worker", action="store_true")
    p.add_argument("--profile")
    p.add_argument("--url", default=DEFAULT_URL)
    p.add_argument("--width", type=int, default=DEFAULT_WIDTH)
    p.add_argument("--height", type=int, default=DEFAULT_HEIGHT)
    p.add_argument("--port-file")
    p.add_argument("--token")
    p.add_argument("--data-dir")
    p.add_argument("--unload-min", type=float, default=DEFAULT_UNLOAD_MIN)
    p.add_argument("--smoke", action="store_true")
    p.add_argument("--smoke-seconds", type=float, default=8)
    p.add_argument("--parent-pid", type=int, default=0)
    args = p.parse_args(argv)
    if args.worker:
        if not (args.profile and args.port_file and args.token):
            print("worker exige --profile --port-file --token", file=sys.stderr)
            return 2
        return _worker_main(args) or 0
    host = DeezerHost(data_dir=args.data_dir, url=args.url, width=args.width,
                      height=args.height, unload_min=args.unload_min)
    if args.smoke:
        return _print_smoke(host, seconds=args.smoke_seconds)
    print("Abrindo Deezer em", host.profile)
    host.show()
    try:
        while host.running():
            time.sleep(0.5)
    except KeyboardInterrupt:
        pass
    finally:
        host.quit()
    return 0


if __name__ == "__main__":
    sys.exit(main())
