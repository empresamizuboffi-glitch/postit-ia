# -*- coding: utf-8 -*-
"""Post-it IA - nucleo: config, hotkeys globais (RegisterHotKey), entrada simulada, som e info do sistema.
Nunca guarda nem imprime chaves de API."""
import ctypes
import ctypes.wintypes as wt
import json
import os
import threading
import time

DIR = os.path.dirname(os.path.abspath(__file__))
CFG_PATH = os.path.join(DIR, "postit_ia.json")
LOG_PATH = os.path.join(DIR, "postit_ia.log")
IS_WIN = os.name == "nt"

try:
    u32 = ctypes.WinDLL("user32", use_last_error=True)
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
except Exception:  # permite py_compile/testes fora do Windows
    u32 = k32 = None


def log(msg):
    """Log curto (sem segredos: quem chama passa texto ja limpo)."""
    try:
        if os.path.exists(LOG_PATH) and os.path.getsize(LOG_PATH) > 512 * 1024:
            os.replace(LOG_PATH, LOG_PATH + ".1")
        with open(LOG_PATH, "a", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + str(msg).replace("\n", " ")[:600] + "\n")
    except Exception:
        pass


# ---------------------------------------------------------------- atalhos padrao
# Evita Ctrl+Alt+Q/W/E/C/1-6/=/[/] (AltGr no teclado ABNT2) e os do LoL Timers/Notebook
# (Ctrl+Alt+1-5, B, C, D, E, H, L, O, R, T, V e Ctrl+Alt+Shift+1-5, Ctrl+Alt+Shift+R do PowerToys).
ACTIONS = [
    # (id, rotulo, atalho padrao)
    ("chat", "Abrir chat IA", "Win+Alt+Space"),
    ("settings", "Configuracoes e atalhos", "Ctrl+Alt+K"),
    ("toggle_window", "Mostrar/ocultar Post-it (bandeja)", "Ctrl+Alt+Z"),
    ("mini", "Modo mini (compacto) liga/desliga", "Ctrl+Alt+X"),
    ("clipboard", "Historico do clipboard", "Win+Alt+V"),
    ("note", "Nota rapida", "Ctrl+Alt+N"),
    ("launcher", "Lancador rapido", "Ctrl+Alt+J"),
    ("stats", "Popup do sistema (CPU/RAM)", "Win+Alt+S"),
    ("screenshot", "Print da tela para o chat", "Win+Alt+P"),
    ("deezer", "Deezer: mostrar/ocultar painel", "Ctrl+Alt+Y"),
    ("deezer_play", "Deezer: play/pause", "Ctrl+Alt+Shift+Space"),
    ("deezer_next", "Deezer: proxima", "Ctrl+Alt+Shift+Right"),
    ("deezer_prev", "Deezer: anterior", "Ctrl+Alt+Shift+Left"),
    ("timer_5", "Timer 5 min", "Ctrl+Alt+F1"),
    ("timer_25", "Timer 25 min (foco)", "Ctrl+Alt+F2"),
    ("timer_new", "Novo timer/alarme", "Ctrl+Alt+F3"),
    ("timer_cancel", "Cancelar todos os timers", "Ctrl+Alt+F4"),
    ("clicker", "Auto clicker iniciar/parar", "F6"),
    ("macro_rec", "Gravar macro (iniciar/parar)", "Ctrl+Alt+F9"),
    ("macro_last", "Rodar ultima macro", "Ctrl+Alt+F10"),
    ("panic", "PARADA DE EMERGENCIA (clicker/macros)", "Ctrl+Alt+Esc"),
]
ACTION_LABEL = {a: l for a, l, _ in ACTIONS}

DEFAULT_CFG = {
    "version": 1,
    "start_in_tray": False,
    "mini": False,
    "hotkeys": {a: k for a, _l, k in ACTIONS},
    "macros": [],          # [{id,name,hotkey,speed,loops,steps:[...]}]
    "timers": [            # presets
        {"id": "t5", "name": "Pausa 5 min", "seconds": 300, "sound": "Alarm01.wav", "repeat": 2, "hotkey": ""},
        {"id": "t25", "name": "Foco 25 min", "seconds": 1500, "sound": "Alarm05.wav", "repeat": 3, "hotkey": ""},
    ],
    "alarms": [],          # [{id,time:"HH:MM",label,sound,days:"todos"}]
    "clicker": {"button": "left", "interval_ms": 100, "count": 0, "mode": "cursor", "x": 0, "y": 0},
    "deezer": {"url": "https://www.deezer.com/br/", "unload_min": 0, "width": 400, "height": 640},
    "chat": {"provider": "auto"},
}


def _merge(base, over):
    out = dict(base)
    for k, v in (over or {}).items():
        if isinstance(v, dict) and isinstance(base.get(k), dict) and k != "hotkeys":
            out[k] = _merge(base[k], v)
        else:
            out[k] = v
    hk = dict(base.get("hotkeys", {}))
    hk.update((over or {}).get("hotkeys", {}) or {})
    out["hotkeys"] = hk
    return out


def load_cfg(path=CFG_PATH):
    try:
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
        if not isinstance(d, dict):
            d = {}
    except Exception:
        d = {}
    return _merge(json.loads(json.dumps(DEFAULT_CFG)), d)


def save_cfg(cfg, path=CFG_PATH):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


# ---------------------------------------------------------------- parse de atalhos
MOD_ALT, MOD_CTRL, MOD_SHIFT, MOD_WIN, MOD_NOREPEAT = 0x1, 0x2, 0x4, 0x8, 0x4000
_MODS = {"CTRL": MOD_CTRL, "CONTROL": MOD_CTRL, "ALT": MOD_ALT, "SHIFT": MOD_SHIFT, "WIN": MOD_WIN}
VK = {"BACKSPACE": 0x08, "TAB": 0x09, "ENTER": 0x0D, "PAUSE": 0x13, "CAPSLOCK": 0x14, "ESC": 0x1B, "SPACE": 0x20,
      "PAGEUP": 0x21, "PAGEDOWN": 0x22, "END": 0x23, "HOME": 0x24, "LEFT": 0x25, "UP": 0x26, "RIGHT": 0x27,
      "DOWN": 0x28, "PRINTSCREEN": 0x2C, "INSERT": 0x2D, "DELETE": 0x2E, ";": 0xBA, "=": 0xBB, ",": 0xBC,
      "-": 0xBD, ".": 0xBE, "/": 0xBF, "`": 0xC0, "[": 0xDB, "\\": 0xDC, "]": 0xDD, "'": 0xDE,
      "NUM*": 0x6A, "NUM+": 0x6B, "NUM-": 0x6D, "NUM.": 0x6E, "NUM/": 0x6F, "SCROLLLOCK": 0x91,
      "MEDIAPLAY": 0xB3, "MEDIANEXT": 0xB0, "MEDIAPREV": 0xB1, "MEDIASTOP": 0xB2,
      "VOLUP": 0xAF, "VOLDOWN": 0xAE, "VOLMUTE": 0xAD}
for _i in range(1, 25):
    VK["F%d" % _i] = 0x6F + _i
for _i in range(10):
    VK["NUM%d" % _i] = 0x60 + _i
    VK[str(_i)] = 0x30 + _i
for _c in "ABCDEFGHIJKLMNOPQRSTUVWXYZ":
    VK[_c] = ord(_c)
_ALIAS = {"ESCAPE": "ESC", "RETURN": "ENTER", "ESPACO": "SPACE", "DEL": "DELETE", "INS": "INSERT", "PGUP": "PAGEUP",
          "PGDN": "PAGEDOWN", "PRIOR": "PAGEUP", "NEXT": "PAGEDOWN", "PRTSC": "PRINTSCREEN", "SETA_DIREITA": "RIGHT"}
VK_NAME = {}
for _k, _v in VK.items():
    VK_NAME.setdefault(_v, _k)
MOD_VKS = {0x10, 0x11, 0x12, 0x5B, 0x5C, 0xA0, 0xA1, 0xA2, 0xA3, 0xA4, 0xA5}


def parse_combo(s):
    """'Ctrl+Alt+S' -> (mods, vk) ou None."""
    if not s or not str(s).strip():
        return None
    parts = [p.strip().upper() for p in str(s).replace(" ", "").split("+")]
    if str(s).strip().endswith("++"):
        parts = parts[:-2] + ["NUM+"]
    mods, key = 0, None
    for p in parts:
        if not p:
            continue
        if p in _MODS:
            mods |= _MODS[p]
        else:
            key = _ALIAS.get(p, p)
    if key is None or key not in VK:
        return None
    return mods, VK[key]


def format_combo(mods, vk):
    out = []
    if mods & MOD_WIN:
        out.append("Win")
    if mods & MOD_CTRL:
        out.append("Ctrl")
    if mods & MOD_ALT:
        out.append("Alt")
    if mods & MOD_SHIFT:
        out.append("Shift")
    name = VK_NAME.get(vk, "VK%02X" % vk)
    out.append(name.capitalize() if len(name) > 1 and name.isalpha() and not name.startswith("F") else name)
    return "+".join(out)


def norm_combo(s):
    p = parse_combo(s)
    return format_combo(*p) if p else ""


# Atalhos ja usados por outras partes do Post-it/PowerToys (para avisar conflito)
RESERVED = {
    "Ctrl+Alt+1": "LoL Timers", "Ctrl+Alt+2": "LoL Timers", "Ctrl+Alt+3": "LoL Timers", "Ctrl+Alt+4": "LoL Timers",
    "Ctrl+Alt+5": "LoL Timers", "Ctrl+Alt+B": "LoL Timers", "Ctrl+Alt+C": "LoL Timers", "Ctrl+Alt+D": "LoL Timers",
    "Ctrl+Alt+E": "LoL Timers", "Ctrl+Alt+H": "LoL Timers", "Ctrl+Alt+V": "LoL Timers", "Ctrl+Alt+L": "LoL Timers",
    "Ctrl+Alt+O": "LoL Timers", "Ctrl+Alt+R": "LoL Timers", "Ctrl+Alt+T": "Traduzir (Notebook)",
    "Ctrl+Alt+P": "outro programa", "Ctrl+Alt+Shift+R": "outro programa",
    "Ctrl+Shift+Z": "PowerToys (recorte)", "Ctrl+Alt+Space": "outro programa",
    "Win+Alt+R": "Xbox Game Bar", "Win+Alt+G": "Xbox Game Bar", "Win+Alt+B": "Xbox Game Bar (HDR)", "Win+Alt+T": "Xbox Game Bar",
    "Win+Alt+M": "Xbox Game Bar", "Win+Alt+W": "Xbox Game Bar", "Win+Alt+D": "Windows (data/hora)", "Win+Alt+Y": "Windows", "Ctrl+K": "PowerToys", "Ctrl+L": "PowerToys",
}
for _i in range(1, 6):
    RESERVED["Ctrl+Alt+Shift+%d" % _i] = "LoL Timers"
RESERVED = {norm_combo(k): v for k, v in RESERVED.items()}
ALTGR_RISK = {"Q", "W", "E", "C", "1", "2", "3", "4", "5", "6", "=", "[", "]", "/"}


def find_conflicts(mapping):
    """mapping: id -> combo. Retorna id -> motivo (duplicado, reservado, AltGr)."""
    seen, out = {}, {}
    for aid, combo in mapping.items():
        c = norm_combo(combo)
        if not c:
            continue
        if c in seen:
            out[aid] = "duplicado com '%s'" % seen[c]
            out.setdefault(seen[c], "duplicado com '%s'" % aid)
        else:
            seen[c] = aid
        if c in RESERVED:
            out[aid] = "ja usado por %s" % RESERVED[c]
        p = parse_combo(c)
        if p and (p[0] & (MOD_CTRL | MOD_ALT)) == (MOD_CTRL | MOD_ALT) and not p[0] & MOD_SHIFT \
                and VK_NAME.get(p[1]) in ALTGR_RISK:
            out.setdefault(aid, "Ctrl+Alt+%s = AltGr no ABNT2 (rouba simbolo)" % VK_NAME.get(p[1]))
    return out


# ---------------------------------------------------------------- gerenciador de hotkeys
WM_HOTKEY, WM_QUIT = 0x0312, 0x0012


class Hotkeys:
    """Uma thread com fila de mensagens propria; RegisterHotKey/GetMessage na mesma thread.
    apply(mapping) troca o conjunto inteiro (reinicia a thread) e devolve {id: erro} do Windows."""

    BASE_ID = 0x5100

    def __init__(self, dispatch):
        self.dispatch = dispatch
        self._th = None
        self._tid = 0
        self.failed = {}
        self.active = {}

    def stop(self):
        th, tid = self._th, self._tid
        if th and th.is_alive() and tid and u32:
            u32.PostThreadMessageW(tid, WM_QUIT, 0, 0)
            th.join(2.0)
        self._th, self._tid = None, 0
        self.active = {}

    def apply(self, mapping):
        self.stop()
        if not u32:
            return {}
        plan = []
        for aid, combo in mapping.items():
            p = parse_combo(combo)
            if p:
                plan.append((aid, p))
        ready = threading.Event()
        res = {"failed": {}, "ok": {}}

        def run():
            self._tid = k32.GetCurrentThreadId()
            ids = {}
            msg = wt.MSG()
            u32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 0)  # cria a fila
            for i, (aid, (mods, vk)) in enumerate(plan):
                hid = self.BASE_ID + i
                if u32.RegisterHotKey(None, hid, mods | MOD_NOREPEAT, vk):
                    ids[hid] = aid
                    res["ok"][aid] = format_combo(mods, vk)
                else:
                    res["failed"][aid] = "em uso por outro programa"
            ready.set()
            try:
                while u32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                    if msg.message == WM_HOTKEY and msg.wParam in ids:
                        try:
                            self.dispatch(ids[msg.wParam])
                        except Exception as e:
                            log("hotkey dispatch erro: %s" % type(e).__name__)
            finally:
                for hid in ids:
                    u32.UnregisterHotKey(None, hid)

        self._th = threading.Thread(target=run, name="postitia-hotkeys", daemon=True)
        self._th.start()
        ready.wait(3.0)
        self.failed = res["failed"]
        self.active = res["ok"]
        return dict(self.failed)


# ---------------------------------------------------------------- entrada simulada
KEYEVENTF_EXTENDEDKEY, KEYEVENTF_KEYUP = 0x1, 0x2
_EXT = {0x21, 0x22, 0x23, 0x24, 0x25, 0x26, 0x27, 0x28, 0x2D, 0x2E, 0x5B, 0x5C, 0x6F, 0xA3, 0xA5, 0x90,
        0xAD, 0xAE, 0xAF, 0xB0, 0xB1, 0xB2, 0xB3}
M_FLAGS = {"left": (0x2, 0x4), "right": (0x8, 0x10), "middle": (0x20, 0x40)}


def dpi_thread():
    """Coordenadas fisicas nesta thread (gravar/reproduzir mouse igual em qualquer escala)."""
    try:
        u32.SetThreadDpiAwarenessContext(ctypes.c_void_p(-4))
    except Exception:
        pass


def key(vk, up=False):
    fl = (KEYEVENTF_EXTENDEDKEY if vk in _EXT else 0) | (KEYEVENTF_KEYUP if up else 0)
    u32.keybd_event(vk, 0, fl, 0)


def tap(vk):
    key(vk); key(vk, True)


def send_combo(combo):
    p = parse_combo(combo)
    if not p:
        return False
    mods, vk = p
    seq = [v for m, v in ((MOD_CTRL, 0x11), (MOD_ALT, 0x12), (MOD_SHIFT, 0x10), (MOD_WIN, 0x5B)) if mods & m]
    for v in seq:
        key(v)
    tap(vk)
    for v in reversed(seq):
        key(v, True)
    return True


def type_text(text):
    """Digita texto unicode via SendInput KEYEVENTF_UNICODE."""
    class KI(ctypes.Structure):
        _fields_ = [("wVk", wt.WORD), ("wScan", wt.WORD), ("dwFlags", wt.DWORD), ("time", wt.DWORD),
                    ("dwExtraInfo", ctypes.c_size_t)]

    class _U(ctypes.Union):
        _fields_ = [("ki", KI), ("pad", ctypes.c_byte * 32)]

    class INP(ctypes.Structure):
        _fields_ = [("type", wt.DWORD), ("u", _U)]
    for ch in str(text):
        for up in (0, 2):
            i = INP(type=1)
            i.u.ki = KI(0, ord(ch) & 0xFFFF, 0x4 | up, 0, 0)
            u32.SendInput(1, ctypes.byref(i), ctypes.sizeof(INP))
        time.sleep(0.004)


def mouse_btn(button, down):
    d, u = M_FLAGS.get(button, M_FLAGS["left"])
    u32.mouse_event(d if down else u, 0, 0, 0, 0)


def click(button="left", x=None, y=None):
    if x is not None and y is not None:
        u32.SetCursorPos(int(x), int(y))
    mouse_btn(button, True)
    mouse_btn(button, False)


def wheel(delta):
    u32.mouse_event(0x0800, 0, 0, ctypes.c_uint32(int(delta) & 0xFFFFFFFF).value, 0)


def cursor_pos():
    pt = wt.POINT()
    u32.GetCursorPos(ctypes.byref(pt))
    return pt.x, pt.y


def foreground_exe():
    """(titulo, exe) da janela ativa."""
    try:
        h = u32.GetForegroundWindow()
        n = u32.GetWindowTextLengthW(h)
        buf = ctypes.create_unicode_buffer(n + 1)
        u32.GetWindowTextW(h, buf, n + 1)
        pid = wt.DWORD()
        u32.GetWindowThreadProcessId(h, ctypes.byref(pid))
        exe = ""
        hp = k32.OpenProcess(0x1000, False, pid.value)
        if hp:
            b = ctypes.create_unicode_buffer(520)
            sz = wt.DWORD(520)
            if k32.QueryFullProcessImageNameW(hp, 0, b, ctypes.byref(sz)):
                exe = os.path.basename(b.value)
            k32.CloseHandle(hp)
        return buf.value, exe
    except Exception:
        return "", ""


GAME_BLOCK = {"league of legends.exe"}   # Vanguard: nada de clique/tecla automatica no LoL


def game_blocked():
    _t, exe = foreground_exe()
    return exe.lower() in GAME_BLOCK


# ---------------------------------------------------------------- som
MEDIA_DIR = r"C:\Windows\Media"


def sound_list():
    try:
        return sorted(f for f in os.listdir(MEDIA_DIR) if f.lower().endswith(".wav"))
    except OSError:
        return []


def sound_path(name):
    if not name:
        return os.path.join(MEDIA_DIR, "Alarm01.wav")
    if os.path.isabs(name):
        return name
    return os.path.join(MEDIA_DIR, name)


def play_sound(name, repeat=1, stop_event=None):
    """Toca em thread propria (nao trava a UI)."""
    def run():
        try:
            import winsound
            p = sound_path(name)
            for _ in range(max(1, int(repeat or 1))):
                if stop_event is not None and stop_event.is_set():
                    break
                if os.path.isfile(p):
                    winsound.PlaySound(p, winsound.SND_FILENAME)
                else:
                    winsound.MessageBeep(0x30)
                    time.sleep(0.6)
        except Exception as e:
            log("som erro: %s" % type(e).__name__)
    threading.Thread(target=run, daemon=True).start()


# ---------------------------------------------------------------- sistema
def sysinfo(top=5):
    import psutil
    vm = psutil.virtual_memory()
    out = {"cpu": psutil.cpu_percent(interval=0.3), "ram_used_gb": round((vm.total - vm.available) / 2**30, 1),
           "ram_total_gb": round(vm.total / 2**30, 1), "ram_free_pct": round(vm.available * 100 / vm.total)}
    try:
        du = psutil.disk_usage("C:\\")
        out["disk_c_free_gb"] = round(du.free / 2**30, 1)
    except Exception:
        pass
    try:
        out["uptime_h"] = round((time.time() - psutil.boot_time()) / 3600, 1)
    except Exception:
        pass
    procs = {}
    for p in psutil.process_iter(["name", "memory_info"]):
        try:
            n = p.info["name"] or "?"
            procs[n] = procs.get(n, 0) + p.info["memory_info"].rss
        except Exception:
            pass
    out["top"] = [(n, round(v / 2**20)) for n, v in sorted(procs.items(), key=lambda x: -x[1])[:top]]
    return out


def sysinfo_text(d=None):
    d = d or sysinfo()
    s = "CPU %s%% | RAM %s/%s GB (%s%% livre)" % (d["cpu"], d["ram_used_gb"], d["ram_total_gb"], d["ram_free_pct"])
    if "disk_c_free_gb" in d:
        s += " | C: %s GB livres" % d["disk_c_free_gb"]
    if "uptime_h" in d:
        s += " | ligado ha %sh" % d["uptime_h"]
    s += "\nMais RAM: " + ", ".join("%s %d MB" % t for t in d["top"])
    return s
