# -*- coding: utf-8 -*-
"""lp_macro.py — Auto clicker + gravador/reprodutor de macros (ctypes/Win32, sem deps).

Modulo independente para o Post-it (Post-it IA). O outro integrador so precisa
importar e ligar os atalhos no gerenciador RegisterHotKey ja existente
(lp_core.Hotkeys). Nao instala um segundo loop de mensagens para atalhos:
os hooks WH_*_LL vivem so na thread privada do gravador.

API resumida
------------
Constantes:
    DEFAULT_CLICKER_HOTKEY   = "F6"
    DEFAULT_EMERGENCY_HOTKEY = "Ctrl+Alt+Esc"
    DEFAULT_MACROS_PATH      # macros.json ao lado deste arquivo
    LPARAM, WPARAM, LRESULT, ULONG_PTR  # tipos ponteiro (corretos no Win64)

Auto clicker:
    clicker = get_clicker()                  # instancia compartilhada com a UI
    clicker.configure(button="left"|"right"|"middle",
                      interval_ms=100, count=0,   # 0 = infinito
                      x=None, y=None)             # None = cursor atual; int = XY fixo
    clicker.start() / .stop() / .toggle()
    clicker.is_running()

Macros:
    engine = get_engine(path=...)            # store + gravador + player
    engine.toggle_record(name=None, stop_combo="Ctrl+Alt+F9")
    engine.play(name) / engine.play_last()
    engine.store.list() / .get(name) / .save(macro) / .delete(name)
    engine.store.export_to(path) / .import_from(path, overwrite=True)

    Macro e um dict JSON:
        {"name": str, "events": [evento, ...], "hotkey": str, "speed": float, "loops": int}
    Evento tecla:  {"t": ms, "kind": "key",   "action": "down"|"up", "vk": int, "scan": int}
    Evento mouse:  {"t": ms, "kind": "mouse", "action": "down"|"up"|"move"|"wheel",
                    "button": "left"|"right"|"middle"|"x1"|"x2"|None,
                    "x": int, "y": int, "data": int}

    Funcoes puras (testaveis no Linux):
        trim_stop_combo(events, combo)   # corta as teclas finais do atalho de parar
        schedule_playback(events, speed) # [(espera_s, evento), ...]
        normalize_macro(obj) / combo_vks(combo)

Parada de emergencia:
    emergency_stop()    # interrompe todos os clickers e players ativos
                        # atalho sugerido: Ctrl+Alt+Esc

DPI:
    Coordenadas do WH_MOUSE_LL so batem com SetCursorPos se o processo/thread
    for DPI-aware. Sem isso, o Windows virtualiza para 96 DPI e o clique
    erra em monitores com escala (125%/150%).

    set_dpi_awareness(enabled=True, scope="thread"|"process")
        scope="thread"  (padrao) — SetThreadDpiAwarenessContext PER_MONITOR_AWARE_V2
                        na thread atual. Seguro depois do Tk ja ter iniciado.
        scope="process" — SetProcessDpiAwareness(PROCESS_PER_MONITOR_DPI_AWARE).
                        Precisa rodar antes de criar janelas; pode falhar se
                        a consciencia ja foi definida. Deixe configuravel
                        porque o integrador pode ja ter chamado isso.
    AutoClicker / MacroRecorder / MacroPlayer aceitam dpi_aware=True e
    aplicam scope="thread" na propria worker.

Como ligar no Hotkeys (RegisterHotKey)
--------------------------------------
    from lp_macro import (
        get_clicker, get_engine, emergency_stop,
        DEFAULT_CLICKER_HOTKEY, DEFAULT_EMERGENCY_HOTKEY,
    )

    clicker, engine = get_clicker(), get_engine(path_do_postit / "macros.json")

    def dispatch(action_id):
        # action_id vem de lp_core.Hotkeys (WM_HOTKEY na thread do manager).
        if action_id == "clicker":
            clicker.toggle()
        elif action_id == "macro_rec":
            engine.stop_combo = cfg["hotkeys"].get("macro_rec", "Ctrl+Alt+F9")
            engine.toggle_record()
        elif action_id == "macro_last":
            engine.play_last()
        elif action_id == "panic":
            emergency_stop()
        elif action_id.startswith("macro:"):
            engine.play(action_id[len("macro:"):])

    mapping = dict(cfg["hotkeys"])          # ja inclui clicker=F6 e panic=Ctrl+Alt+Esc
    for m in engine.store.list():
        if m.get("hotkey"):
            mapping["macro:" + m["name"]] = m["hotkey"]
    hotkeys.apply(mapping)                  # lp_core.Hotkeys.apply

    Opcional: se lp_core.game_blocked() for True (LoL/Vanguard), nao chame
    start()/play() — este modulo nao bloqueia sozinho, para ficar desacoplado.

UI (opcional):
    build_macro_tab(parent, theme) -> frame Tk
    theme usa as chaves do postit_hud.py: BG, CARD, GOLD, FG, MUTED, RED,
    GREEN, BORDER, CARD_HOVER e fontes font_ui / font_title / font_code.
"""
from __future__ import annotations

import ctypes
import json
import os
import sys
import threading
import time

# --------------------------------------------------------------------------- tipos ponteiro (Win64 = LLP64: c_long tem 32 bits; LPARAM precisa de 64)
# Nunca usar ctypes.c_long para LPARAM / LRESULT / ULONG_PTR.
LPARAM = ctypes.c_ssize_t
WPARAM = ctypes.c_size_t
LRESULT = ctypes.c_ssize_t
ULONG_PTR = ctypes.c_size_t

DEFAULT_CLICKER_HOTKEY = "F6"
DEFAULT_EMERGENCY_HOTKEY = "Ctrl+Alt+Esc"
DEFAULT_MACROS_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "macros.json")
IS_WIN = sys.platform == "win32"

WH_KEYBOARD_LL, WH_MOUSE_LL = 13, 14
WM_QUIT = 0x0012
WM_KEYDOWN, WM_KEYUP, WM_SYSKEYDOWN, WM_SYSKEYUP = 0x0100, 0x0101, 0x0104, 0x0105
WM_MOUSEMOVE, WM_LBUTTONDOWN, WM_LBUTTONUP = 0x0200, 0x0201, 0x0202
WM_RBUTTONDOWN, WM_RBUTTONUP = 0x0204, 0x0205
WM_MBUTTONDOWN, WM_MBUTTONUP = 0x0207, 0x0208
WM_MOUSEWHEEL, WM_XBUTTONDOWN, WM_XBUTTONUP, WM_MOUSEHWHEEL = 0x020A, 0x020B, 0x020C, 0x020E

LLKHF_INJECTED = 0x00000010
LLMHF_INJECTED = 0x00000001
KEYEVENTF_EXTENDEDKEY, KEYEVENTF_KEYUP = 0x0001, 0x0002
MOUSEEVENTF_MOVE, MOUSEEVENTF_ABSOLUTE = 0x0001, 0x8000
MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP = 0x0002, 0x0004
MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP = 0x0008, 0x0010
MOUSEEVENTF_MIDDLEDOWN, MOUSEEVENTF_MIDDLEUP = 0x0020, 0x0040
MOUSEEVENTF_XDOWN, MOUSEEVENTF_XUP = 0x0080, 0x0100
MOUSEEVENTF_WHEEL, MOUSEEVENTF_HWHEEL = 0x0800, 0x1000
XBUTTON1, XBUTTON2 = 0x0001, 0x0002
INPUT_MOUSE, INPUT_KEYBOARD = 0, 1
SM_XVIRTUALSCREEN, SM_YVIRTUALSCREEN = 76, 77
SM_CXVIRTUALSCREEN, SM_CYVIRTUALSCREEN = 78, 79
PROCESS_PER_MONITOR_DPI_AWARE = 2
DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 = ctypes.c_void_p(-4)

# teclas estendidas (mesmo conjunto pratico do lp_core)
_EXT = {0x21, 0x22, 0x23, 0x24, 0x25, 0x26, 0x27, 0x28, 0x2D, 0x2E, 0x5B, 0x5C, 0x6F, 0xA3, 0xA5, 0x90,
        0xAD, 0xAE, 0xAF, 0xB0, 0xB1, 0xB2, 0xB3}
_BTN_FLAGS = {
    "left": (MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP, 0),
    "right": (MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP, 0),
    "middle": (MOUSEEVENTF_MIDDLEDOWN, MOUSEEVENTF_MIDDLEUP, 0),
    "x1": (MOUSEEVENTF_XDOWN, MOUSEEVENTF_XUP, XBUTTON1),
    "x2": (MOUSEEVENTF_XDOWN, MOUSEEVENTF_XUP, XBUTTON2),
}
_MOUSE_MSG = {
    WM_LBUTTONDOWN: ("left", "down"), WM_LBUTTONUP: ("left", "up"),
    WM_RBUTTONDOWN: ("right", "down"), WM_RBUTTONUP: ("right", "up"),
    WM_MBUTTONDOWN: ("middle", "down"), WM_MBUTTONUP: ("middle", "up"),
    WM_XBUTTONDOWN: (None, "down"), WM_XBUTTONUP: (None, "up"),
}
_MOD_NAMES = {"CTRL": "ctrl", "CONTROL": "ctrl", "ALT": "alt", "SHIFT": "shift", "WIN": "win", "WINDOWS": "win"}
_VK = {"BACKSPACE": 0x08, "TAB": 0x09, "ENTER": 0x0D, "PAUSE": 0x13, "CAPSLOCK": 0x14, "ESC": 0x1B,
       "SPACE": 0x20, "PAGEUP": 0x21, "PAGEDOWN": 0x22, "END": 0x23, "HOME": 0x24, "LEFT": 0x25,
       "UP": 0x26, "RIGHT": 0x27, "DOWN": 0x28, "PRINTSCREEN": 0x2C, "INSERT": 0x2D, "DELETE": 0x2E,
       ";": 0xBA, "=": 0xBB, ",": 0xBC, "-": 0xBD, ".": 0xBE, "/": 0xBF, "`": 0xC0, "[": 0xDB,
       "\\": 0xDC, "]": 0xDD, "'": 0xDE, "NUM*": 0x6A, "NUM+": 0x6B, "NUM-": 0x6D, "NUM.": 0x6E,
       "NUM/": 0x6F, "SCROLLLOCK": 0x91, "MEDIAPLAY": 0xB3, "MEDIANEXT": 0xB0, "MEDIAPREV": 0xB1,
       "MEDIASTOP": 0xB2, "VOLUP": 0xAF, "VOLDOWN": 0xAE, "VOLMUTE": 0xAD}
for _i in range(1, 25):
    _VK["F%d" % _i] = 0x6F + _i
for _i in range(10):
    _VK["NUM%d" % _i] = 0x60 + _i
    _VK[str(_i)] = 0x30 + _i
for _c in "ABCDEFGHIJKLMNOPQRSTUVWXYZ":
    _VK[_c] = ord(_c)
_ALIAS = {"ESCAPE": "ESC", "RETURN": "ENTER", "ESPACO": "SPACE", "DEL": "DELETE", "INS": "INSERT",
          "PGUP": "PAGEUP", "PGDN": "PAGEDOWN", "PRIOR": "PAGEUP", "NEXT": "PAGEDOWN", "PRTSC": "PRINTSCREEN"}
# variantes esquerda/direita de cada modificador
_MOD_VKS = {
    "ctrl": (0x11, 0xA2, 0xA3),
    "alt": (0x12, 0xA4, 0xA5),
    "shift": (0x10, 0xA0, 0xA1),
    "win": (0x5B, 0x5C),
}

# DPI padrao do modulo (configuravel antes de gravar/reproduzir)
DPI_AWARE_DEFAULT = True

# --- estruturas Win32 (definidas sempre, para testes de sizeof/argtypes no Linux)

class POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


class KBDLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [
        ("vkCode", ctypes.c_uint32),
        ("scanCode", ctypes.c_uint32),
        ("flags", ctypes.c_uint32),
        ("time", ctypes.c_uint32),
        ("dwExtraInfo", ULONG_PTR),
    ]


class MSLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [
        ("pt", POINT),
        ("mouseData", ctypes.c_uint32),
        ("flags", ctypes.c_uint32),
        ("time", ctypes.c_uint32),
        ("dwExtraInfo", ULONG_PTR),
    ]


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", ctypes.c_long),
        ("dy", ctypes.c_long),
        ("mouseData", ctypes.c_uint32),
        ("dwFlags", ctypes.c_uint32),
        ("time", ctypes.c_uint32),
        ("dwExtraInfo", ULONG_PTR),
    ]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", ctypes.c_uint16),
        ("wScan", ctypes.c_uint16),
        ("dwFlags", ctypes.c_uint32),
        ("time", ctypes.c_uint32),
        ("dwExtraInfo", ULONG_PTR),
    ]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [("uMsg", ctypes.c_uint32), ("wParamL", ctypes.c_uint16), ("wParamH", ctypes.c_uint16)]


class _INPUTunion(ctypes.Union):
    _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT), ("hi", HARDWAREINPUT)]


class INPUT(ctypes.Structure):
    _fields_ = [("type", ctypes.c_uint32), ("union", _INPUTunion)]


class MSG(ctypes.Structure):
    _fields_ = [
        ("hWnd", ctypes.c_void_p),
        ("message", ctypes.c_uint32),
        ("wParam", WPARAM),
        ("lParam", LPARAM),
        ("time", ctypes.c_uint32),
        ("pt", POINT),
    ]


# WINFUNCTYPE so existe no Windows (stdcall). No Linux usamos CFUNCTYPE so para os testes de assinatura.
_FUNCTYPE = getattr(ctypes, "WINFUNCTYPE", None) or ctypes.CFUNCTYPE
HOOKPROC = _FUNCTYPE(LRESULT, ctypes.c_int, WPARAM, LPARAM)

u32 = k32 = shcore = None
if IS_WIN:
    u32 = ctypes.WinDLL("user32", use_last_error=True)
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    try:
        shcore = ctypes.WinDLL("shcore", use_last_error=True)
    except OSError:
        shcore = None


def bind_user32(dll):
    """Declara argtypes corretos (LPARAM 64-bit). Usado no Windows e nos testes."""
    dll.CallNextHookEx.argtypes = [ctypes.c_void_p, ctypes.c_int, WPARAM, LPARAM]
    dll.CallNextHookEx.restype = LRESULT
    dll.SetWindowsHookExW.argtypes = [ctypes.c_int, HOOKPROC, ctypes.c_void_p, ctypes.c_uint32]
    dll.SetWindowsHookExW.restype = ctypes.c_void_p
    dll.UnhookWindowsHookEx.argtypes = [ctypes.c_void_p]
    dll.UnhookWindowsHookEx.restype = ctypes.c_int
    dll.GetMessageW.argtypes = [ctypes.POINTER(MSG), ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32]
    dll.GetMessageW.restype = ctypes.c_int
    dll.PeekMessageW.argtypes = [ctypes.POINTER(MSG), ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_uint32]
    dll.PeekMessageW.restype = ctypes.c_int
    dll.TranslateMessage.argtypes = [ctypes.POINTER(MSG)]
    dll.TranslateMessage.restype = ctypes.c_int
    dll.DispatchMessageW.argtypes = [ctypes.POINTER(MSG)]
    dll.DispatchMessageW.restype = LRESULT
    dll.PostThreadMessageW.argtypes = [ctypes.c_uint32, ctypes.c_uint32, WPARAM, LPARAM]
    dll.PostThreadMessageW.restype = ctypes.c_int
    dll.SendInput.argtypes = [ctypes.c_uint32, ctypes.POINTER(INPUT), ctypes.c_int]
    dll.SendInput.restype = ctypes.c_uint32
    dll.SetCursorPos.argtypes = [ctypes.c_int, ctypes.c_int]
    dll.SetCursorPos.restype = ctypes.c_int
    dll.GetCursorPos.argtypes = [ctypes.POINTER(POINT)]
    dll.GetCursorPos.restype = ctypes.c_int
    dll.GetSystemMetrics.argtypes = [ctypes.c_int]
    dll.GetSystemMetrics.restype = ctypes.c_int
    if hasattr(dll, "SetThreadDpiAwarenessContext"):
        dll.SetThreadDpiAwarenessContext.argtypes = [ctypes.c_void_p]
        dll.SetThreadDpiAwarenessContext.restype = ctypes.c_void_p
    return dll


if u32 is not None:
    bind_user32(u32)
    if k32 is not None:
        k32.GetCurrentThreadId.restype = ctypes.c_uint32
        k32.GetModuleHandleW.argtypes = [ctypes.c_wchar_p]
        k32.GetModuleHandleW.restype = ctypes.c_void_p
    if shcore is not None and hasattr(shcore, "SetProcessDpiAwareness"):
        shcore.SetProcessDpiAwareness.argtypes = [ctypes.c_int]
        shcore.SetProcessDpiAwareness.restype = ctypes.c_long  # HRESULT (32-bit mesmo no Win64)


# --------------------------------------------------------------------------- DPI

def set_dpi_awareness(enabled=True, scope="thread"):
    """Ativa (ou nao) consciencia de DPI. Veja o docstring do modulo.

    Retorna True se a API foi chamada com sucesso, False se desligado/indisponivel.
    """
    if not enabled or not IS_WIN or u32 is None:
        return False
    try:
        if scope == "process" and shcore is not None:
            hr = shcore.SetProcessDpiAwareness(PROCESS_PER_MONITOR_DPI_AWARE)
            return hr == 0 or hr == -2147024891  # S_OK ou E_ACCESSDENIED (ja definido)
        if hasattr(u32, "SetThreadDpiAwarenessContext"):
            prev = u32.SetThreadDpiAwarenessContext(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2)
            return bool(prev) or True
    except Exception:
        return False
    return False


# --------------------------------------------------------------------------- combo / trim / agenda (puro, roda no Linux)

def parse_combo(s):
    """'Ctrl+Alt+Esc' -> (frozenset mods, vk) ou None. mods em {'ctrl','alt','shift','win'}."""
    if not s or not str(s).strip():
        return None
    raw = str(s).strip()
    parts = [p.strip().upper() for p in raw.replace(" ", "").split("+")]
    if raw.endswith("++"):
        parts = parts[:-2] + ["NUM+"]
    mods, key = set(), None
    for p in parts:
        if not p:
            continue
        if p in _MOD_NAMES:
            mods.add(_MOD_NAMES[p])
        else:
            key = _ALIAS.get(p, p)
    if key is None or key not in _VK:
        return None
    return frozenset(mods), _VK[key]


def combo_vks(combo):
    """Retorna (conjunto de VKs do atalho incluindo L/R, vk principal) ou (set(), None)."""
    p = parse_combo(combo)
    if not p:
        return set(), None
    mods, main = p
    vks = {main}
    for m in mods:
        vks.update(_MOD_VKS.get(m, ()))
    return vks, main


def _vk_of(ev):
    try:
        return int(ev.get("vk", 0))
    except (TypeError, ValueError):
        return 0


def trim_stop_combo(events, combo, window_ms=800):
    """Remove do final da gravacao as teclas do atalho que parou o gravador.

    Procura o ultimo key-down da tecla principal do combo e corta dali ate o
    fim, incluindo downs de modificadores imediatamente anteriores (dentro de
    window_ms). Se a tecla principal nao aparecer, corta so um sufixo continuo
    de teclas do conjunto do combo (ups soltos).
    """
    evs = list(events or [])
    vks, main = combo_vks(combo)
    if not evs or not vks or main is None:
        return evs

    last_main = None
    for i in range(len(evs) - 1, -1, -1):
        e = evs[i]
        if e.get("kind") == "key" and e.get("action") == "down" and _vk_of(e) == main:
            last_main = i
            break

    if last_main is None:
        i = len(evs)
        while i > 0:
            e = evs[i - 1]
            if e.get("kind") == "key" and _vk_of(e) in vks:
                i -= 1
            else:
                break
        return evs[:i]

    start = last_main
    t_main = float(evs[last_main].get("t", 0) or 0)
    j = last_main - 1
    while j >= 0:
        e = evs[j]
        if e.get("kind") != "key" or _vk_of(e) not in vks:
            break
        if t_main - float(e.get("t", 0) or 0) > window_ms:
            break
        start = j
        j -= 1
    return evs[:start]


def schedule_playback(events, speed=1.0):
    """[(espera_s, evento), ...] a partir de t em ms. speed=2 toca 2x mais rapido."""
    try:
        speed = float(speed)
    except (TypeError, ValueError):
        speed = 1.0
    if speed <= 0:
        speed = 0.01
    out, prev = [], 0.0
    for ev in events or []:
        try:
            t = float(ev.get("t", 0) or 0)
        except (TypeError, ValueError):
            t = prev
        wait = max(0.0, (t - prev) / speed / 1000.0)
        out.append((wait, ev))
        prev = t
    return out


def normalize_event(ev):
    if not isinstance(ev, dict):
        return None
    kind = ev.get("kind") or ev.get("type")
    if kind not in ("key", "mouse"):
        return None
    try:
        t = float(ev.get("t", 0) or 0)
    except (TypeError, ValueError):
        t = 0.0
    out = {"t": max(0.0, t), "kind": kind, "action": ev.get("action") or "down"}
    if kind == "key":
        out["vk"] = int(ev.get("vk") or 0)
        out["scan"] = int(ev.get("scan") or ev.get("scanCode") or 0)
    else:
        out["x"] = int(ev.get("x") or 0)
        out["y"] = int(ev.get("y") or 0)
        out["button"] = ev.get("button")
        out["data"] = int(ev.get("data") or 0)
    return out


def normalize_macro(obj, default_name="macro"):
    if not isinstance(obj, dict):
        return None
    name = str(obj.get("name") or default_name).strip() or default_name
    raw = obj.get("events")
    if raw is None:
        raw = obj.get("steps") or []
    events = []
    for ev in raw:
        n = normalize_event(ev)
        if n:
            events.append(n)
    try:
        speed = float(obj.get("speed", 1.0) or 1.0)
    except (TypeError, ValueError):
        speed = 1.0
    try:
        loops = int(obj.get("loops", 1) or 1)
    except (TypeError, ValueError):
        loops = 1
    return {
        "name": name,
        "events": events,
        "hotkey": str(obj.get("hotkey") or ""),
        "speed": speed if speed > 0 else 1.0,
        "loops": loops if loops >= 0 else 1,  # 0 = infinito na reproducao
    }


# --------------------------------------------------------------------------- store JSON

def _atomic_write(path, data):
    folder = os.path.dirname(os.path.abspath(path)) or "."
    os.makedirs(folder, exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def load_macros_file(path):
    """Le um arquivo (lista nua ou {"macros": [...]}). Devolve lista normalizada."""
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except FileNotFoundError:
        return []
    except (json.JSONDecodeError, OSError, TypeError):
        return []
    if isinstance(data, dict):
        raw = data.get("macros") or data.get("items") or []
    elif isinstance(data, list):
        raw = data
    else:
        raw = []
    out, used = [], set()
    for i, item in enumerate(raw):
        m = normalize_macro(item, default_name="macro_%d" % (i + 1))
        if not m:
            continue
        base = m["name"]
        n, k = base, 2
        while n.lower() in used:
            n = "%s_%d" % (base, k)
            k += 1
        m["name"] = n
        used.add(n.lower())
        out.append(m)
    return out


def save_macros_file(path, macros):
    payload = {"version": 1, "macros": [normalize_macro(m) for m in macros if normalize_macro(m)]}
    _atomic_write(path, payload)
    return payload


class MacroStore:
    """Persistencia de macros por nome (save sobrescreve o mesmo nome)."""

    def __init__(self, path=None):
        self.path = path or DEFAULT_MACROS_PATH
        self._lock = threading.Lock()
        self._items = load_macros_file(self.path)

    def reload(self):
        with self._lock:
            self._items = load_macros_file(self.path)
            return list(self._items)

    def list(self):
        with self._lock:
            return [dict(m, events=list(m["events"])) for m in self._items]

    def names(self):
        with self._lock:
            return [m["name"] for m in self._items]

    def get(self, name):
        if not name:
            return None
        key = str(name).lower()
        with self._lock:
            for m in self._items:
                if m["name"].lower() == key:
                    return dict(m, events=list(m["events"]))
        return None

    def save(self, macro):
        m = normalize_macro(macro)
        if not m:
            raise ValueError("macro invalida")
        with self._lock:
            items = [x for x in self._items if x["name"].lower() != m["name"].lower()]
            items.append(m)
            self._items = items
            save_macros_file(self.path, self._items)
        return m

    def delete(self, name):
        if not name:
            return False
        key = str(name).lower()
        with self._lock:
            before = len(self._items)
            self._items = [m for m in self._items if m["name"].lower() != key]
            if len(self._items) == before:
                return False
            save_macros_file(self.path, self._items)
            return True

    def export_to(self, path, names=None):
        want = None if names is None else {str(n).lower() for n in names}
        with self._lock:
            items = [m for m in self._items if want is None or m["name"].lower() in want]
        save_macros_file(path, items)
        return len(items)

    def import_from(self, path, overwrite=True):
        incoming = load_macros_file(path)
        added = 0
        with self._lock:
            have = {m["name"].lower(): i for i, m in enumerate(self._items)}
            for m in incoming:
                k = m["name"].lower()
                if k in have:
                    if not overwrite:
                        continue
                    self._items[have[k]] = m
                else:
                    have[k] = len(self._items)
                    self._items.append(m)
                added += 1
            save_macros_file(self.path, self._items)
        return added


# --------------------------------------------------------------------------- registro global / emergencia

_active_lock = threading.Lock()
_active = set()


def _register(obj):
    with _active_lock:
        _active.add(obj)


def _unregister(obj):
    with _active_lock:
        _active.discard(obj)


def emergency_stop():
    """Para imediatamente todos os auto clickers, players e gravadores ativos."""
    with _active_lock:
        objs = list(_active)
    for o in objs:
        try:
            o.stop()
        except Exception:
            pass
    return len(objs)


def _wait(seconds, stop_event):
    """Espera 'seconds' com CPU baixa. Retorna False se foi interrompido."""
    if seconds <= 0:
        return not stop_event.is_set()
    end = time.perf_counter() + seconds
    while not stop_event.is_set():
        left = end - time.perf_counter()
        if left <= 0:
            return True
        time.sleep(left if left < 0.02 else 0.02)
    return False


# --------------------------------------------------------------------------- input (Win32 ou injetavel)

def _cursor_pos():
    if not IS_WIN or u32 is None:
        return 0, 0
    pt = POINT()
    if u32.GetCursorPos(ctypes.byref(pt)):
        return int(pt.x), int(pt.y)
    return 0, 0


def _send_input(inp):
    if not IS_WIN or u32 is None:
        return 0
    return u32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(INPUT))


def _key_input(vk, up=False, scan=0):
    inp = INPUT()
    inp.type = INPUT_KEYBOARD
    fl = KEYEVENTF_KEYUP if up else 0
    if int(vk) in _EXT:
        fl |= KEYEVENTF_EXTENDEDKEY
    inp.union.ki = KEYBDINPUT(int(vk) & 0xFFFF, int(scan) & 0xFFFF, fl, 0, 0)
    return _send_input(inp)


def _mouse_input(flags, data=0, dx=0, dy=0):
    inp = INPUT()
    inp.type = INPUT_MOUSE
    inp.union.mi = MOUSEINPUT(int(dx), int(dy), int(data) & 0xFFFFFFFF, int(flags), 0, 0)
    return _send_input(inp)


def _move_cursor(x, y):
    if not IS_WIN or u32 is None:
        return
    u32.SetCursorPos(int(x), int(y))


def win_click(button="left", x=None, y=None):
    """Um clique via SendInput. Se x/y forem dados, move antes."""
    if x is not None and y is not None:
        _move_cursor(x, y)
    down, up, data = _BTN_FLAGS.get(button, _BTN_FLAGS["left"])
    _mouse_input(down, data)
    _mouse_input(up, data)


def dispatch_event(ev):
    """Reproduz um evento normalizado (Win32). Sem efeito no Linux."""
    if not ev:
        return
    if ev.get("kind") == "key":
        _key_input(ev.get("vk") or 0, up=(ev.get("action") == "up"), scan=ev.get("scan") or 0)
        return
    action = ev.get("action")
    x, y = ev.get("x"), ev.get("y")
    if action == "move" or x is not None:
        if x is not None and y is not None:
            _move_cursor(x, y)
    if action == "wheel":
        flags = MOUSEEVENTF_HWHEEL if ev.get("button") == "hwheel" else MOUSEEVENTF_WHEEL
        _mouse_input(flags, ev.get("data") or 0)
        return
    button = ev.get("button")
    if button in _BTN_FLAGS and action in ("down", "up"):
        down, up, data = _BTN_FLAGS[button]
        extra = ev.get("data") or data
        _mouse_input(down if action == "down" else up, extra)


# --------------------------------------------------------------------------- AutoClicker

_MISSING = object()


class AutoClicker:
    """Clicker em thread propria, sleep curto, CPU baixa."""

    def __init__(self, click_fn=None, pos_fn=None, dpi_aware=None):
        self.click_fn = click_fn or win_click
        self.pos_fn = pos_fn or _cursor_pos
        self.dpi_aware = DPI_AWARE_DEFAULT if dpi_aware is None else bool(dpi_aware)
        self.button = "left"
        self.interval_ms = 100
        self.count = 0  # 0 = infinito
        self.x = None
        self.y = None
        self._stop = threading.Event()
        self._th = None
        self._lock = threading.Lock()
        self.clicks_done = 0

    def configure(self, button=None, interval_ms=None, count=_MISSING, x=_MISSING, y=_MISSING):
        """button, interval_ms, count=0 (infinito), x/y (None = cursor atual).
        Omitir x/y preserva o valor anterior; configure(x=None, y=None) volta ao cursor."""
        with self._lock:
            if button in _BTN_FLAGS:
                self.button = button
            if interval_ms is not None:
                try:
                    self.interval_ms = max(1, int(interval_ms))
                except (TypeError, ValueError):
                    pass
            if count is not _MISSING and count is not None:
                try:
                    self.count = max(0, int(count))
                except (TypeError, ValueError):
                    pass
            if x is not _MISSING or y is not _MISSING:
                xx = self.x if x is _MISSING else x
                yy = self.y if y is _MISSING else y
                self.x = None if xx is None else int(xx)
                self.y = None if yy is None else int(yy)
        return self

    def snapshot(self):
        with self._lock:
            return {
                "button": self.button,
                "interval_ms": self.interval_ms,
                "count": self.count,
                "x": self.x,
                "y": self.y,
            }

    def is_running(self):
        th = self._th
        return bool(th and th.is_alive())

    def start(self):
        if self.is_running():
            return False
        cfg = self.snapshot()
        if cfg["x"] is not None and cfg["y"] is None:
            cfg["y"] = 0
        if cfg["y"] is not None and cfg["x"] is None:
            cfg["x"] = 0
        self._stop.clear()
        self.clicks_done = 0
        self._th = threading.Thread(target=self._run, args=(cfg,), name="lp-autoclicker", daemon=True)
        _register(self)
        self._th.start()
        return True

    def stop(self):
        self._stop.set()
        th = self._th
        if th and th.is_alive() and threading.current_thread() is not th:
            th.join(1.5)
        self._th = None
        _unregister(self)
        return True

    def toggle(self):
        if self.is_running():
            self.stop()
            return False
        self.start()
        return True

    def _run(self, cfg):
        try:
            if self.dpi_aware:
                set_dpi_awareness(True, scope="thread")
            interval = max(1, int(cfg["interval_ms"])) / 1000.0
            limit = int(cfg["count"])  # 0 = infinito
            button = cfg["button"] if cfg["button"] in _BTN_FLAGS else "left"
            fixed = cfg["x"] is not None and cfg["y"] is not None
            n = 0
            while not self._stop.is_set():
                if limit and n >= limit:
                    break
                if fixed:
                    x, y = cfg["x"], cfg["y"]
                else:
                    x, y = self.pos_fn()
                try:
                    self.click_fn(button, x, y)
                except Exception:
                    break
                n += 1
                self.clicks_done = n
                if limit and n >= limit:
                    break
                if not _wait(interval, self._stop):
                    break
        finally:
            _unregister(self)
            self._th = None



# --------------------------------------------------------------------------- gravador

class MacroRecorder:
    """Hooks WH_KEYBOARD_LL + WH_MOUSE_LL numa thread com loop de mensagens."""

    def __init__(self, dpi_aware=None, move_min_px=2, move_min_ms=8):
        self.dpi_aware = DPI_AWARE_DEFAULT if dpi_aware is None else bool(dpi_aware)
        self.move_min_px = max(0, int(move_min_px))
        self.move_min_ms = max(0, int(move_min_ms))
        self._stop = threading.Event()
        self._ready = threading.Event()
        self._th = None
        self._tid = 0
        self._events = []
        self._lock = threading.Lock()
        self._t0 = 0.0
        self._last_move = None  # (t, x, y)
        self._error = None
        # manter referencia aos callbacks (senao o GC destroi o HOOKPROC)
        self._kb_cb = None
        self._ms_cb = None
        self._kb_hook = None
        self._ms_hook = None

    def is_recording(self):
        th = self._th
        return bool(th and th.is_alive())

    def events(self):
        with self._lock:
            return list(self._events)

    def start(self):
        if self.is_recording():
            return False
        if not IS_WIN or u32 is None:
            raise RuntimeError("MacroRecorder requer Windows (hooks WH_*_LL)")
        self._stop.clear()
        self._ready.clear()
        self._error = None
        with self._lock:
            self._events = []
            self._last_move = None
        self._th = threading.Thread(target=self._run, name="lp-macro-hooks", daemon=True)
        _register(self)
        self._th.start()
        if not self._ready.wait(3.0):
            self.stop()
            raise RuntimeError(self._error or "falha ao instalar hooks")
        if self._error:
            self.stop()
            raise RuntimeError(self._error)
        return True

    def stop(self, combo=None):
        """Encerra os hooks e devolve os eventos, ja com o atalho de parar cortado se combo vier."""
        self._stop.set()
        th, tid = self._th, self._tid
        if th and th.is_alive() and tid and u32 is not None:
            try:
                u32.PostThreadMessageW(tid, WM_QUIT, 0, 0)
            except Exception:
                pass
            if threading.current_thread() is not th:
                th.join(2.0)
        self._th = None
        self._tid = 0
        _unregister(self)
        evs = self.events()
        if combo:
            evs = trim_stop_combo(evs, combo)
            with self._lock:
                self._events = list(evs)
        return evs

    def _now_ms(self):
        return (time.perf_counter() - self._t0) * 1000.0

    def _push(self, ev):
        with self._lock:
            self._events.append(ev)

    def _kb_proc(self, nCode, wParam, lParam):
        try:
            if nCode >= 0 and lParam:
                info = ctypes.cast(lParam, ctypes.POINTER(KBDLLHOOKSTRUCT)).contents
                if not (info.flags & LLKHF_INJECTED):
                    action = "up" if wParam in (WM_KEYUP, WM_SYSKEYUP) else "down"
                    self._push({"t": self._now_ms(), "kind": "key", "action": action,
                                "vk": int(info.vkCode), "scan": int(info.scanCode)})
        except Exception:
            pass
        return u32.CallNextHookEx(self._kb_hook, nCode, wParam, lParam)

    def _ms_proc(self, nCode, wParam, lParam):
        try:
            if nCode >= 0 and lParam:
                info = ctypes.cast(lParam, ctypes.POINTER(MSLLHOOKSTRUCT)).contents
                if not (info.flags & LLMHF_INJECTED):
                    self._on_mouse(int(wParam), info)
        except Exception:
            pass
        return u32.CallNextHookEx(self._ms_hook, nCode, wParam, lParam)

    def _on_mouse(self, msg, info):
        t = self._now_ms()
        x, y = int(info.pt.x), int(info.pt.y)
        data = int(info.mouseData)
        hi = (data >> 16) & 0xFFFF
        if hi >= 0x8000:
            hi_s = hi - 0x10000
        else:
            hi_s = hi
        if msg == WM_MOUSEMOVE:
            last = self._last_move
            if last and (t - last[0]) < self.move_min_ms and abs(x - last[1]) < self.move_min_px and abs(y - last[2]) < self.move_min_px:
                return
            self._last_move = (t, x, y)
            self._push({"t": t, "kind": "mouse", "action": "move", "button": None, "x": x, "y": y, "data": 0})
            return
        if msg in (WM_MOUSEWHEEL, WM_MOUSEHWHEEL):
            self._push({"t": t, "kind": "mouse", "action": "wheel",
                        "button": "hwheel" if msg == WM_MOUSEHWHEEL else "wheel",
                        "x": x, "y": y, "data": hi_s})
            return
        mapped = _MOUSE_MSG.get(msg)
        if not mapped:
            return
        button, action = mapped
        if button is None:
            button = "x2" if (hi & 0xFFFF) == 2 or (data >> 16) == 2 else "x1"
        self._push({"t": t, "kind": "mouse", "action": action, "button": button, "x": x, "y": y, "data": 0})

    def _run(self):
        self._kb_hook = self._ms_hook = None
        try:
            if self.dpi_aware:
                set_dpi_awareness(True, scope="thread")
            self._tid = k32.GetCurrentThreadId()
            self._t0 = time.perf_counter()
            # Cria a fila de mensagens da thread antes de instalar o hook
            msg = MSG()
            u32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 0)
            self._kb_cb = HOOKPROC(self._kb_proc)
            self._ms_cb = HOOKPROC(self._ms_proc)
            hmod = k32.GetModuleHandleW(None)
            self._kb_hook = u32.SetWindowsHookExW(WH_KEYBOARD_LL, self._kb_cb, hmod, 0)
            self._ms_hook = u32.SetWindowsHookExW(WH_MOUSE_LL, self._ms_cb, hmod, 0)
            if not self._kb_hook or not self._ms_hook:
                self._error = "SetWindowsHookExW falhou (err=%s)" % ctypes.get_last_error()
                self._ready.set()
                return
            self._ready.set()
            while not self._stop.is_set():
                r = u32.GetMessageW(ctypes.byref(msg), None, 0, 0)
                if r <= 0:  # WM_QUIT ou erro
                    break
                u32.TranslateMessage(ctypes.byref(msg))
                u32.DispatchMessageW(ctypes.byref(msg))
        except Exception as e:
            self._error = "%s: %s" % (type(e).__name__, e)
            self._ready.set()
        finally:
            if self._kb_hook and u32 is not None:
                try:
                    u32.UnhookWindowsHookEx(self._kb_hook)
                except Exception:
                    pass
            if self._ms_hook and u32 is not None:
                try:
                    u32.UnhookWindowsHookEx(self._ms_hook)
                except Exception:
                    pass
            self._kb_hook = self._ms_hook = None
            self._tid = 0
            _unregister(self)


# --------------------------------------------------------------------------- player

class MacroPlayer:
    def __init__(self, send_fn=None, dpi_aware=None):
        self.send_fn = send_fn or dispatch_event
        self.dpi_aware = DPI_AWARE_DEFAULT if dpi_aware is None else bool(dpi_aware)
        self._stop = threading.Event()
        self._th = None
        self.loops_done = 0
        self.events_done = 0

    def is_playing(self):
        th = self._th
        return bool(th and th.is_alive())

    def play(self, events, speed=1.0, loops=1):
        """Toca em background. loops=0 significa infinito. stop() interrompe a qualquer momento."""
        if self.is_playing():
            self.stop()
        plan = schedule_playback(events, speed)
        try:
            loops = int(loops)
        except (TypeError, ValueError):
            loops = 1
        if loops < 0:
            loops = 1
        self._stop.clear()
        self.loops_done = 0
        self.events_done = 0
        self._th = threading.Thread(target=self._run, args=(plan, loops), name="lp-macro-play", daemon=True)
        _register(self)
        self._th.start()
        return True

    def stop(self):
        self._stop.set()
        th = self._th
        if th and th.is_alive() and threading.current_thread() is not th:
            th.join(2.0)
        self._th = None
        _unregister(self)
        return True

    def _run(self, plan, loops):
        try:
            if self.dpi_aware:
                set_dpi_awareness(True, scope="thread")
            n = 0
            while not self._stop.is_set():
                if loops and n >= loops:
                    break
                for wait, ev in plan:
                    if not _wait(wait, self._stop):
                        return
                    try:
                        self.send_fn(ev)
                    except Exception:
                        return
                    self.events_done += 1
                n += 1
                self.loops_done = n
        finally:
            _unregister(self)
            self._th = None


# --------------------------------------------------------------------------- fachada

class MacroEngine:
    def __init__(self, path=None, dpi_aware=None):
        self.store = MacroStore(path or DEFAULT_MACROS_PATH)
        self.recorder = MacroRecorder(dpi_aware=dpi_aware)
        self.player = MacroPlayer(dpi_aware=dpi_aware)
        self.last_name = None
        self.stop_combo = "Ctrl+Alt+F9"
        self._pending_name = None

    def is_recording(self):
        return self.recorder.is_recording()

    def is_playing(self):
        return self.player.is_playing()

    def toggle_record(self, name=None, stop_combo=None):
        if self.recorder.is_recording():
            combo = stop_combo or self.stop_combo
            evs = self.recorder.stop(combo=combo)
            name = (name or self._pending_name or self._autoname()).strip()
            macro = {"name": name, "events": evs, "hotkey": "", "speed": 1.0, "loops": 1}
            self.store.save(macro)
            self.last_name = name
            self._pending_name = None
            return macro
        self.player.stop()
        self._pending_name = name
        self.recorder.start()
        return None

    def play(self, name=None, speed=None, loops=None):
        m = self.store.get(name or self.last_name)
        if not m:
            return False
        self.player.stop()
        self.last_name = m["name"]
        self.player.play(
            m["events"],
            speed=m["speed"] if speed is None else speed,
            loops=m["loops"] if loops is None else loops,
        )
        return True

    def play_last(self):
        return self.play()

    def _autoname(self):
        existing = {n.lower() for n in self.store.names()}
        i = 1
        while True:
            n = "macro_%d" % i
            if n not in existing:
                return n
            i += 1


_clicker = None
_engine = None
_singleton_lock = threading.Lock()


def get_clicker(**kw):
    global _clicker
    with _singleton_lock:
        if _clicker is None:
            _clicker = AutoClicker(**kw)
        return _clicker


def get_engine(path=None, **kw):
    global _engine
    with _singleton_lock:
        if _engine is None:
            _engine = MacroEngine(path=path, **kw)
        elif path and os.path.abspath(path) != os.path.abspath(_engine.store.path):
            _engine = MacroEngine(path=path, **kw)
        return _engine


def set_engine(engine):
    global _engine
    with _singleton_lock:
        _engine = engine
    return engine


def reset_singletons():
    """Util para testes: solta as instancias globais (nao para as ja em execucao)."""
    global _clicker, _engine
    with _singleton_lock:
        _clicker = None
        _engine = None


# --------------------------------------------------------------------------- UI Tk (opcional)

_THEME_FALLBACK = {
    "BG": "#0a0a0c",
    "CARD": "#141417",
    "CARD_HOVER": "#202026",
    "BORDER": "#2c2c33",
    "GOLD": "#E5E7EB",
    "FG": "#f1f5f9",
    "MUTED": "#8a8f9c",
    "RED": "#f87171",
    "GREEN": "#4ade80",
    "font_ui": "Segoe UI",
    "font_title": "Segoe UI",
    "font_code": "Consolas",
}


def _theme_get(theme, key):
    if theme is None:
        return _THEME_FALLBACK[key]
    if isinstance(theme, dict):
        return theme.get(key, theme.get(key.lower(), _THEME_FALLBACK[key]))
    return getattr(theme, key, _THEME_FALLBACK[key])


def build_macro_tab(parent, theme):
    """Aba de configuracao: clicker + lista de macros (gravar, tocar, atalho, apagar)."""
    import tkinter as tk

    BG = _theme_get(theme, "BG")
    CARD = _theme_get(theme, "CARD")
    BORDER = _theme_get(theme, "BORDER")
    GOLD = _theme_get(theme, "GOLD")
    FG = _theme_get(theme, "FG")
    MUTED = _theme_get(theme, "MUTED")
    RED = _theme_get(theme, "RED")
    GREEN = _theme_get(theme, "GREEN")
    fui = _theme_get(theme, "font_ui")
    fti = _theme_get(theme, "font_title")
    fco = _theme_get(theme, "font_code")

    clicker = get_clicker()
    engine = get_engine()

    root = tk.Frame(parent, bg=BG)
    root.pack(fill="both", expand=True)

    def _hdr(text, color=GOLD):
        tk.Label(root, text=text.upper(), bg=BG, fg=color, font=(fti, 8, "bold"),
                 anchor="w").pack(fill="x", padx=10, pady=(10, 2))

    def _entry(parent_, width=8, **kw):
        e = tk.Entry(parent_, width=width, bg=CARD, fg=FG, insertbackground=GOLD, relief="flat",
                     font=(fco, 9), highlightthickness=1, highlightbackground=BORDER,
                     highlightcolor=GOLD, **kw)
        return e

    def _btn(parent_, text, cmd, color=GOLD, **pack):
        b = tk.Button(parent_, text=text, command=cmd, bg=CARD, fg=color, activebackground=CARD,
                      activeforeground=GOLD, relief="flat", bd=0, font=(fui, 8, "bold"),
                      highlightthickness=1, highlightbackground=BORDER, cursor="hand2", padx=8, pady=3)
        b.pack(**pack)
        return b

    # ---- clicker
    _hdr("Auto clicker  ·  atalho %s" % DEFAULT_CLICKER_HOTKEY)
    row = tk.Frame(root, bg=BG)
    row.pack(fill="x", padx=10, pady=2)
    btn_var = tk.StringVar(value=clicker.button)
    for lab, val in (("Esquerdo", "left"), ("Direito", "right"), ("Meio", "middle")):
        tk.Radiobutton(row, text=lab, value=val, variable=btn_var, bg=BG, fg=FG, selectcolor=CARD,
                       activebackground=BG, activeforeground=GOLD, font=(fui, 8), bd=0,
                       highlightthickness=0, takefocus=0).pack(side="left", padx=(0, 8))

    row2 = tk.Frame(root, bg=BG)
    row2.pack(fill="x", padx=10, pady=2)
    tk.Label(row2, text="Intervalo ms", bg=BG, fg=MUTED, font=(fui, 8)).pack(side="left")
    ent_ms = _entry(row2, 6)
    ent_ms.pack(side="left", padx=(4, 12))
    ent_ms.insert(0, str(clicker.interval_ms))
    tk.Label(row2, text="Qtd (0=∞)", bg=BG, fg=MUTED, font=(fui, 8)).pack(side="left")
    ent_n = _entry(row2, 5)
    ent_n.pack(side="left", padx=(4, 12))
    ent_n.insert(0, str(clicker.count))

    row3 = tk.Frame(root, bg=BG)
    row3.pack(fill="x", padx=10, pady=2)
    pos_var = tk.StringVar(value="cursor" if clicker.x is None else "fixed")
    tk.Radiobutton(row3, text="Cursor atual", value="cursor", variable=pos_var, bg=BG, fg=FG,
                   selectcolor=CARD, activebackground=BG, font=(fui, 8), bd=0,
                   highlightthickness=0).pack(side="left")
    tk.Radiobutton(row3, text="XY fixo", value="fixed", variable=pos_var, bg=BG, fg=FG,
                   selectcolor=CARD, activebackground=BG, font=(fui, 8), bd=0,
                   highlightthickness=0).pack(side="left", padx=(8, 4))
    tk.Label(row3, text="X", bg=BG, fg=MUTED, font=(fui, 8)).pack(side="left")
    ent_x = _entry(row3, 6)
    ent_x.pack(side="left", padx=3)
    ent_x.insert(0, "" if clicker.x is None else str(clicker.x))
    tk.Label(row3, text="Y", bg=BG, fg=MUTED, font=(fui, 8)).pack(side="left")
    ent_y = _entry(row3, 6)
    ent_y.pack(side="left", padx=3)
    ent_y.insert(0, "" if clicker.y is None else str(clicker.y))

    row4 = tk.Frame(root, bg=BG)
    row4.pack(fill="x", padx=10, pady=(4, 2))
    st_click = tk.Label(row4, text="parado", bg=BG, fg=MUTED, font=(fui, 8))
    st_click.pack(side="left")

    def _read_xy():
        if pos_var.get() != "fixed":
            return None, None
        try:
            return int(ent_x.get() or 0), int(ent_y.get() or 0)
        except ValueError:
            return 0, 0

    def _apply_clicker():
        try:
            ms = int(ent_ms.get() or 100)
        except ValueError:
            ms = 100
        try:
            n = int(ent_n.get() or 0)
        except ValueError:
            n = 0
        x, y = _read_xy()
        clicker.configure(button=btn_var.get(), interval_ms=ms, count=n, x=x, y=y)

    def _toggle_clicker():
        _apply_clicker()
        clicker.toggle()
        _refresh_clicker()

    _btn(row4, "Iniciar / Parar (%s)" % DEFAULT_CLICKER_HOTKEY, _toggle_clicker, GREEN, side="right")

    def _refresh_clicker():
        if clicker.is_running():
            st_click.config(text="clicando… %d" % clicker.clicks_done, fg=GREEN)
        else:
            st_click.config(text="parado", fg=MUTED)
        try:
            root.after(200, _refresh_clicker)
        except Exception:
            pass

    # ---- macros
    _hdr("Macros")
    body = tk.Frame(root, bg=BG)
    body.pack(fill="both", expand=True, padx=10, pady=2)
    lb = tk.Listbox(body, bg=CARD, fg=FG, selectbackground=BORDER, selectforeground=GOLD,
                    relief="flat", highlightthickness=1, highlightbackground=BORDER,
                    font=(fco, 9), height=7, activestyle="none")
    lb.pack(side="left", fill="both", expand=True)
    sb = tk.Scrollbar(body, command=lb.yview, bg=CARD, troughcolor=BG, highlightthickness=0)
    sb.pack(side="left", fill="y")
    lb.config(yscrollcommand=sb.set)

    def _selected_name():
        sel = lb.curselection()
        if not sel:
            return None
        line = lb.get(sel[0])
        return line.split("  ·  ")[0].strip()

    def _reload_list(select=None):
        lb.delete(0, "end")
        names = []
        for m in engine.store.list():
            hk = m.get("hotkey") or "—"
            line = "%s  ·  %s  ·  %.2gx %s" % (m["name"], hk, float(m.get("speed") or 1),
                                                "∞" if int(m.get("loops") or 1) == 0 else ("x%d" % int(m.get("loops") or 1)))
            lb.insert("end", line)
            names.append(m["name"])
        if select and select in names:
            lb.selection_set(names.index(select))

    rowm = tk.Frame(root, bg=BG)
    rowm.pack(fill="x", padx=10, pady=4)
    tk.Label(rowm, text="Nome", bg=BG, fg=MUTED, font=(fui, 8)).pack(side="left")
    ent_name = _entry(rowm, 14)
    ent_name.pack(side="left", padx=4)
    tk.Label(rowm, text="Atalho", bg=BG, fg=MUTED, font=(fui, 8)).pack(side="left")
    ent_hk = _entry(rowm, 14)
    ent_hk.pack(side="left", padx=4)
    tk.Label(rowm, text="Vel.", bg=BG, fg=MUTED, font=(fui, 8)).pack(side="left")
    ent_sp = _entry(rowm, 5)
    ent_sp.pack(side="left", padx=4)
    ent_sp.insert(0, "1.0")
    tk.Label(rowm, text="Loops", bg=BG, fg=MUTED, font=(fui, 8)).pack(side="left")
    ent_lp = _entry(rowm, 4)
    ent_lp.pack(side="left", padx=4)
    ent_lp.insert(0, "1")

    st_mac = tk.Label(root, text="", bg=BG, fg=MUTED, font=(fui, 8), anchor="w")
    st_mac.pack(fill="x", padx=10)

    def _fill_from_sel(_evt=None):
        n = _selected_name()
        m = engine.store.get(n) if n else None
        if not m:
            return
        ent_name.delete(0, "end")
        ent_name.insert(0, m["name"])
        ent_hk.delete(0, "end")
        ent_hk.insert(0, m.get("hotkey") or "")
        ent_sp.delete(0, "end")
        ent_sp.insert(0, str(m.get("speed") or 1))
        ent_lp.delete(0, "end")
        ent_lp.insert(0, str(m.get("loops") or 1))

    lb.bind("<<ListboxSelect>>", _fill_from_sel)

    def _toggle_rec():
        name = (ent_name.get() or "").strip() or None
        try:
            if engine.is_recording():
                macro = engine.toggle_record(name=name, stop_combo=engine.stop_combo)
                st_mac.config(text="gravado: %s (%d eventos)" % (macro["name"], len(macro["events"])), fg=GREEN)
                _reload_list(select=macro["name"])
                ent_name.delete(0, "end")
                ent_name.insert(0, macro["name"])
            else:
                engine.toggle_record(name=name)
                st_mac.config(text="gravando… use o atalho de novo para parar", fg=GOLD)
        except Exception as e:
            st_mac.config(text="erro ao gravar: %s" % e, fg=RED)

    def _play():
        name = (ent_name.get() or "").strip() or _selected_name()
        if not name:
            st_mac.config(text="escolha uma macro", fg=RED)
            return
        try:
            sp = float(ent_sp.get() or 1)
        except ValueError:
            sp = 1.0
        try:
            lp = int(ent_lp.get() or 1)
        except ValueError:
            lp = 1
        m = engine.store.get(name)
        if m:
            m["speed"], m["loops"] = sp, lp
            engine.store.save(m)
        if engine.play(name, speed=sp, loops=lp):
            st_mac.config(text="reproduzindo %s" % name, fg=GREEN)
            _reload_list(select=name)
        else:
            st_mac.config(text="macro nao encontrada", fg=RED)

    def _save_hotkey():
        name = (ent_name.get() or "").strip() or _selected_name()
        m = engine.store.get(name) if name else None
        if not m:
            st_mac.config(text="escolha uma macro para editar o atalho", fg=RED)
            return
        hk = (ent_hk.get() or "").strip()
        if hk and not parse_combo(hk):
            st_mac.config(text="atalho invalido", fg=RED)
            return
        try:
            sp = float(ent_sp.get() or 1)
        except ValueError:
            sp = m.get("speed") or 1
        try:
            lp = int(ent_lp.get() or 1)
        except ValueError:
            lp = m.get("loops") or 1
        new_name = (ent_name.get() or "").strip() or m["name"]
        if new_name != m["name"]:
            engine.store.delete(m["name"])
            m["name"] = new_name
        m["hotkey"], m["speed"], m["loops"] = hk, sp, lp
        engine.store.save(m)
        st_mac.config(text="salvo: %s" % m["name"], fg=GREEN)
        _reload_list(select=m["name"])

    def _delete():
        name = _selected_name() or (ent_name.get() or "").strip()
        if not name:
            return
        if engine.store.delete(name):
            st_mac.config(text="apagado: %s" % name, fg=MUTED)
            _reload_list()
        else:
            st_mac.config(text="nao achei %s" % name, fg=RED)

    def _panic():
        emergency_stop()
        if engine.is_recording():
            engine.recorder.stop()
        st_mac.config(text="parada de emergencia", fg=RED)
        _refresh_clicker()

    rowb = tk.Frame(root, bg=BG)
    rowb.pack(fill="x", padx=10, pady=(2, 8))
    _btn(rowb, "Gravar", _toggle_rec, GOLD, side="left", padx=(0, 4))
    _btn(rowb, "Reproduzir", _play, GREEN, side="left", padx=4)
    _btn(rowb, "Salvar atalho", _save_hotkey, GOLD, side="left", padx=4)
    _btn(rowb, "Apagar", _delete, RED, side="left", padx=4)
    _btn(rowb, "PARAR (%s)" % DEFAULT_EMERGENCY_HOTKEY, _panic, RED, side="right")

    def _refresh_mac():
        if engine.is_recording():
            st_mac.config(text="gravando… %d eventos" % len(engine.recorder.events()), fg=GOLD)
        elif engine.is_playing():
            st_mac.config(text="reproduzindo… eventos %d" % engine.player.events_done, fg=GREEN)
        try:
            root.after(250, _refresh_mac)
        except Exception:
            pass

    _reload_list()
    _refresh_clicker()
    _refresh_mac()
    root._lp_reload = _reload_list  # para o integrador recarregar apos import
    return root
