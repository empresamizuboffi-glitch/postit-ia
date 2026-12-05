# -*- coding: utf-8 -*-
"""Post-it IA - integra no Post-it: bandeja, atalhos globais, chat com IA, ferramentas das APIs, timers/alarmes,
modo mini, configuracoes (atalhos/macros/clicker/Deezer) e popups uteis. Tudo preguicoso (cria so quando usa)."""
import ctypes
import json
import os
import re
import sys
import threading
import time
import traceback

import tkinter as tk
from tkinter import ttk, filedialog

import lp_core as C

DIR = C.DIR
VENDOR = os.path.join(DIR, "vendor")
if os.path.isdir(VENDOR) and VENDOR not in sys.path:
    sys.path.append(VENDOR)          # pystray/pywebview locais do Post-it (nada instalado no sistema)
OVERRIDE_ENV = os.path.join(DIR, ".secrets", "postit_ia.env")
_fs = [p for p in (os.environ.get("POSTIT_ENV_FILES") or "").split(os.pathsep) if p]
if OVERRIDE_ENV not in _fs:          # chaves editadas nas Configuracoes vencem (so neste processo)
    os.environ["POSTIT_ENV_FILES"] = os.pathsep.join([OVERRIDE_ENV] + _fs)

HIST_PATH = os.path.join(DIR, "postit_chat_history.json")
NOTES_PATH = os.path.join(DIR, "postit_notas_rapidas.md")
ASSETS = os.path.join(DIR, "assets")

BG = "#0a0a0c"; BG2 = "#0d0d10"; CARD = "#141417"; CARD_HOVER = "#202026"; BORDER = "#2c2c33"
GOLD = "#E5E7EB"; FG = "#f1f5f9"; MUTED = "#8a8f9c"; RED = "#f87171"; GREEN = "#4ade80"; YELLOW = "#facc15"
INK = "#0a0a0c"
THEME = {"BG": BG, "CARD": CARD, "CARD_HOVER": CARD_HOVER, "BORDER": BORDER, "GOLD": GOLD, "FG": FG, "MUTED": MUTED,
         "RED": RED, "GREEN": GREEN, "font_ui": "Segoe UI", "font_title": "Segoe UI Semibold", "font_code": "Consolas"}
FONT = ("Segoe UI", 9)
FONT_B = ("Segoe UI Semibold", 9)
MONO = ("Consolas", 9)


def _btn(parent, text, cmd, fg=GOLD, bg=CARD, **kw):
    b = tk.Label(parent, text=text, bg=bg, fg=fg, font=kw.pop("font", FONT_B), padx=kw.pop("padx", 7), pady=kw.pop("pady", 3),
                 cursor="hand2", highlightthickness=1, highlightbackground=BORDER)
    b.bind("<Button-1>", lambda e: cmd())
    b.bind("<Enter>", lambda e: b.config(bg=CARD_HOVER))
    b.bind("<Leave>", lambda e: b.config(bg=bg))
    return b


def _top(master, title, w, h, x=None, y=None, topmost=True):
    tl = tk.Toplevel(master)
    tl.title(title)
    tl.configure(bg=BG)
    try:
        tl.iconphoto(False, tk.PhotoImage(file=os.path.join(ASSETS, "postit_icon.png")))
    except Exception:
        pass
    sw, sh = tl.winfo_screenwidth(), tl.winfo_screenheight()
    x = sw - w - 30 if x is None else x
    y = max(10, sh - h - 70) if y is None else y
    tl.geometry("%dx%d+%d+%d" % (w, h, max(0, x), max(0, y)))
    if topmost and not C.game_blocked():      # com o LoL em primeiro plano nao cobre o jogo
        tl.attributes("-topmost", True)
    tl.bind("<Escape>", lambda e: tl.destroy())
    return tl


def _scroll_frame(parent):
    outer = tk.Frame(parent, bg=BG)
    cv = tk.Canvas(outer, bg=BG, highlightthickness=0, bd=0)
    sb = tk.Scrollbar(outer, orient="vertical", command=cv.yview)
    inner = tk.Frame(cv, bg=BG)
    inner.bind("<Configure>", lambda e: cv.configure(scrollregion=cv.bbox("all")))
    win = cv.create_window((0, 0), window=inner, anchor="nw")
    cv.bind("<Configure>", lambda e: cv.itemconfig(win, width=e.width))
    cv.configure(yscrollcommand=sb.set)
    cv.pack(side="left", fill="both", expand=True)
    sb.pack(side="right", fill="y")

    def wheel(e):
        cv.yview_scroll(int(-e.delta / 120), "units")
    outer.bind("<Enter>", lambda e: cv.bind_all("<MouseWheel>", wheel))
    outer.bind("<Leave>", lambda e: cv.unbind_all("<MouseWheel>"))
    return outer, inner


# ====================================================================== microfone (MCI, sem dependencias)
class Mic:
    def __init__(self):
        self.on = False
        self.path = None
        try:
            self.mci = ctypes.WinDLL("winmm").mciSendStringW
        except Exception:
            self.mci = None

    def _c(self, cmd):
        buf = ctypes.create_unicode_buffer(256)
        err = self.mci(cmd, buf, 255, None)
        if err:
            raise RuntimeError("microfone: erro MCI %d" % err)
        return buf.value

    def start(self):
        if not self.mci:
            raise RuntimeError("MCI indisponivel")
        try:
            self._c("close lpmic")
        except Exception:
            pass
        self._c("open new type waveaudio alias lpmic")
        for c in ("set lpmic bitspersample 16", "set lpmic channels 1", "set lpmic samplespersec 16000"):
            try:
                self._c(c)
            except Exception:
                pass
        self._c("record lpmic")
        self.on = True
        self.t0 = time.time()

    def stop(self):
        import tempfile
        self.path = os.path.join(tempfile.gettempdir(), "postit_mic_%d.wav" % int(time.time()))
        try:
            self._c("stop lpmic")
            self._c('save lpmic "%s"' % self.path)
        finally:
            try:
                self._c("close lpmic")
            except Exception:
                pass
            self.on = False
        return self.path


# ====================================================================== Post-it IA
class PostitIA:
    def __init__(self, app):
        self.app = app
        self.r = app.r
        self.cfg = C.load_cfg()
        import lp_tools as T
        self.T = T
        for t in T.TOOLS:
            self.cfg["hotkeys"].setdefault(t[0], t[3])
        self.cfg.setdefault("tools_off", [])
        self.hotkeys = C.Hotkeys(self._on_hotkey)
        self.hk_failed = {}
        self.chat = None
        self.settings = None
        self.history = self._load_hist()
        self.timers = []         # ativos: {id,label,end,sound,repeat}
        self.approvals = {}      # aprovacoes pendentes (chat/celular): id -> {desc, req, deny}
        self._timer_job = None
        self._alarm_fired = {}
        self.mic = Mic()
        self._mic_tool = None
        self.tray = None
        self.deezer = None
        self.macro = None
        self._mini = None
        self._busy = 0
        self._init_macro()
        self.apply_hotkeys()
        self.r.after(1200, self._start_tray)
        self.r.after(20000, self._alarm_loop)
        if os.environ.get("POSTIT_PLUS_TEST") == "1":     # canal de teste (so quando lancado com a variavel)
            self.r.after(1500, self._test_poll)

    # ------------------------------------------------------------ util
    def ui(self, fn, *a):
        try:
            self.r.after(0, lambda: fn(*a))
        except Exception:
            pass

    def toast(self, msg, ok=True):
        try:
            self.app.toast(msg, ok)
        except Exception:
            pass
        C.log(("OK " if ok else "ERRO ") + str(msg)[:200])

    def notify(self, title, msg):
        try:
            if self.tray is not None:
                self.tray.notify(str(msg)[:250], str(title)[:60])
        except Exception:
            pass

    def save(self):
        try:
            C.save_cfg(self.cfg)
        except Exception as e:
            self.toast("Nao salvei a config (%s)" % type(e).__name__, False)

    def clip_text(self):
        try:
            return self.r.clipboard_get()
        except Exception:
            return ""

    def set_clip(self, text):
        self.r.clipboard_clear()
        self.r.clipboard_append(text)

    def bg(self, fn, done=None, err=None):
        """Roda fn numa thread; done/err voltam na UI."""
        def run():
            try:
                res = fn()
            except Exception as e:
                msg = self._clean(e)
                C.log("erro: %s\n%s" % (msg, self._clean(traceback.format_exc()[-800:])))
                if err:
                    self.ui(err, msg)
                return
            if done:
                self.ui(done, res)
        threading.Thread(target=run, daemon=True).start()

    @staticmethod
    def _clean(e):
        try:
            import ai_router
            return ai_router._clean(str(e), 300)
        except Exception:
            return type(e).__name__

    # ------------------------------------------------------------ atalhos
    def mapping(self):
        off = set(self.cfg.get("tools_off") or [])
        m = {k: v for k, v in self.cfg["hotkeys"].items() if v and k not in off}
        for t in self.cfg.get("timers") or []:
            if t.get("hotkey"):
                m["timer:" + t["id"]] = t["hotkey"]
        if self.macro:
            try:
                for mc in self.macro.store.list():
                    if mc.get("hotkey"):
                        m["macro:" + mc["name"]] = mc["hotkey"]
            except Exception:
                pass
        return m

    def apply_hotkeys(self):
        self.hk_failed = self.hotkeys.apply(self.mapping())
        if self.hk_failed:
            C.log("atalhos que falharam: %s" % self.hk_failed)
        return self.hk_failed

    def _on_hotkey(self, aid):
        # thread dos hotkeys: panico age na hora, o resto vai para a UI
        if aid == "panic":
            self.panic()
            return
        if aid == "clicker":
            self.ui(self.clicker_toggle)
            return
        self.ui(self.run_action, aid)

    def run_action(self, aid):
        C.log("atalho: %s" % aid)
        a = {
            "chat": self.open_chat, "settings": self.open_settings, "toggle_window": self.toggle_window,
            "mini": self.toggle_mini, "clipboard": self.clip_popup, "note": self.note_popup, "launcher": self.launcher,
            "stats": self.stats_popup, "screenshot": self.shot_to_chat, "deezer": lambda: self.deezer_cmd("toggle"),
            "deezer_play": lambda: self.deezer_cmd("play_pause"), "deezer_next": lambda: self.deezer_cmd("next"),
            "deezer_prev": lambda: self.deezer_cmd("prev"), "timer_5": lambda: self.add_timer(300, "Timer 5 min"),
            "timer_25": lambda: self.add_timer(1500, "Foco 25 min", "Alarm05.wav", 3), "timer_new": self.timer_dialog,
            "timer_cancel": self.cancel_timers, "macro_rec": self.macro_rec, "macro_last": self.macro_last,
        }.get(aid)
        if a:
            return a()
        if aid.startswith("timer:"):
            t = next((x for x in self.cfg.get("timers") or [] if x["id"] == aid[6:]), None)
            if t:
                self.add_timer(t["seconds"], t["name"], t.get("sound"), t.get("repeat", 2))
            return
        if aid.startswith("macro:"):
            return self.macro_play(aid[6:])
        if aid in self.T.TOOL:
            return self.tool(aid)

    # ------------------------------------------------------------ bandeja
    def _start_tray(self):
        try:
            import pystray
            from PIL import Image
            img = Image.open(os.path.join(ASSETS, "postit_icon.png"))
        except Exception as e:
            C.log("bandeja indisponivel: %s" % type(e).__name__)
            return
        M = pystray.MenuItem
        menu = pystray.Menu(
            M("Mostrar / ocultar Post-it", lambda i, it: self.ui(self.toggle_window), default=True),
            M("Chat IA", lambda i, it: self.ui(self.open_chat)),
            M("Deezer", lambda i, it: self.ui(self.deezer_cmd, "toggle")),
            M("Timer / alarme...", lambda i, it: self.ui(self.timer_dialog)),
            M("Fila de tarefas", lambda i, it: self.ui(self.open_queue)),
            M("Lancador rapido", lambda i, it: self.ui(self.launcher)),
            M("Configuracoes e atalhos", lambda i, it: self.ui(self.open_settings)),
            M("Modo mini", lambda i, it: self.ui(self.toggle_mini), checked=lambda it: bool(self.cfg.get("mini"))),
            M("Parar clicker/macros (emergencia)", lambda i, it: self.panic()),
            pystray.Menu.SEPARATOR,
            M("Sair", lambda i, it: self.ui(self.quit)),
        )
        self.tray = pystray.Icon("postit_postit", img, "Post-it IA", menu)
        try:
            self.tray.run_detached()
        except Exception:
            threading.Thread(target=self.tray.run, daemon=True).start()
        C.log("bandeja ok")

    def hidden(self):
        return bool(getattr(self.app, "_lp_hidden", False))

    def hide_window(self):
        if getattr(self.app, "game_on", False):
            self.toast("Modo Game ligado: o Post-it fica visivel")
            return
        self.app._lp_hidden = True
        self.r.withdraw()

    def show_window(self):
        self.app._lp_hidden = False
        try:
            self.app._ping_now.set()      # ping/contexto ficaram parados enquanto estava na bandeja
        except Exception:
            pass
        self.r.deiconify()
        self.r.attributes("-topmost", True)
        self.r.lift()

    def toggle_window(self):
        if self.hidden() or self.r.state() == "withdrawn":
            self.show_window()
        else:
            self.hide_window()

    def quit(self):
        try:
            self.panic(silent=True)
        except Exception:
            pass
        try:
            self.hotkeys.stop()
        except Exception:
            pass
        try:
            if self.deezer is not None:
                self.deezer.quit()
        except Exception:
            pass
        try:
            if self.tray is not None:
                self.tray.stop()
        except Exception:
            pass
        self.app._lp_quitting = True
        self.app.close()

    # ------------------------------------------------------------ modo mini
    def toggle_mini(self):
        self.cfg["mini"] = not self.cfg.get("mini")
        self.save()
        if self.app.collapsed:
            self.apply_mini()
        self.toast("Modo mini " + ("ligado" if self.cfg["mini"] else "desligado"))

    def _build_mini(self):
        f = tk.Frame(self.r, bg="#010101", cursor="hand2")
        cv = tk.Canvas(f, width=92, height=40, bg="#010101", highlightthickness=0, bd=0, cursor="hand2")
        cv.pack()
        pts = [8, 1, 84, 1, 91, 1, 91, 8, 91, 32, 91, 39, 84, 39, 8, 39, 1, 39, 1, 32, 1, 8, 1, 1]
        cv.create_polygon(pts, smooth=True, fill=BG2, outline=GOLD, width=1)
        cv.create_text(20, 20, text="LN", fill=GOLD, font=("Segoe UI Semibold", 11, "bold"))
        self._mini_ram = cv.create_text(60, 14, text="RAM --", fill=FG, font=("Consolas", 8, "bold"))
        self._mini_cpu = cv.create_text(60, 27, text="CPU --", fill=MUTED, font=("Consolas", 7))
        for w in (f, cv):
            w.bind("<ButtonPress-1>", self.app._pill_press)
            w.bind("<B1-Motion>", self.app._pill_move)
            w.bind("<ButtonRelease-1>", self.app._pill_release)
        self._mini = (f, cv)

    def apply_mini(self):
        """Chamado depois do collapse: troca a pilula grande pela mini (92x40)."""
        app = self.app
        if not app.collapsed or getattr(app, "_anim", False):
            return
        if self._mini is None:
            self._build_mini()
        f, cv = self._mini
        if self.cfg.get("mini"):
            app.pill.pack_forget()
            f.pack(anchor="ne")
            x, y = self.r.winfo_x(), self.r.winfo_y()
            cw = self.r.winfo_width()
            if cw > 100:      # vinha da pilula grande: alinha pela direita
                x = x + cw - 92
            self.r.geometry("92x40+%d+%d" % (x, y))
            self.refresh_mini()
        else:
            f.pack_forget()
            app.pill.pack(anchor="ne")
            x, y = getattr(app, "_cpos", (self.r.winfo_x(), self.r.winfo_y()))
            self.r.geometry("176x114+%d+%d" % (x, y))

    def refresh_mini(self):
        if self._mini is None or not self.cfg.get("mini"):
            return
        try:
            st = _RAM_STATUS() if _RAM_STATUS else None      # GlobalMemoryStatusEx do postit_hud (barato)
            load = st[0] if st else 0
            free_pct = 100.0 * st[1] / st[2] if st and st[2] else 100
            try:
                import psutil
                cpu = psutil.cpu_percent(interval=None)       # nao bloqueia: % desde a ultima chamada
            except Exception:
                cpu = 0
            _f, cv = self._mini
            cv.itemconfig(self._mini_ram, text="RAM %d%%" % load, fill=RED if free_pct < 15 else FG)
            cv.itemconfig(self._mini_cpu, text="CPU %d%%" % cpu)
        except Exception:
            pass

    # ------------------------------------------------------------ historico do chat
    def _load_hist(self):
        try:
            with open(HIST_PATH, encoding="utf-8") as f:
                h = json.load(f)
            return h if isinstance(h, list) else []
        except Exception:
            return []

    def _save_hist(self):
        try:
            with open(HIST_PATH + ".tmp", "w", encoding="utf-8") as f:
                json.dump(self.history[-300:], f, ensure_ascii=False)
            os.replace(HIST_PATH + ".tmp", HIST_PATH)
        except Exception:
            pass

    def add_hist(self, role, text, meta=""):
        self.history.append({"role": role, "text": text, "meta": meta, "ts": time.strftime("%d/%m %H:%M")})
        if len(self.history) > 300:
            del self.history[:-300]
        self._save_hist()
        if self.chat is not None and self.chat.alive():
            self.chat.render_msg(self.history[-1])

    # ------------------------------------------------------------ chat
    def open_chat(self, prefill=None):
        if self.chat is None or not self.chat.alive():
            import lp_chat
            self.chat = lp_chat.ChatWindow(self)
        self.chat.show(prefill)
        return self.chat

    def open_queue(self):
        import lp_queue
        return lp_queue.open_queue(self)

    def ask_chat(self, text, attachments=()):
        """Entrada unica: chat, comandos de voz e atalhos que caem no chat."""
        import lp_chat
        lp_chat.process(self, text, list(attachments))

    # ------------------------------------------------------------ ferramentas das APIs
    def tool(self, tid, arg=None, to_chat=None):
        T = self.T
        if tid in (self.cfg.get("tools_off") or []):
            self.toast("%s esta desligada nas Configuracoes" % tid, False)
            return
        _id, api, label, _hk, kind = T.TOOL[tid]
        if arg is None:
            if kind == "clip":
                arg = self.clip_text().strip()
                if not arg:
                    self.open_chat()
                    self.toast("%s: copie um texto primeiro (ou escreva no chat)" % api, False)
                    return
            elif kind == "url":
                arg = self.clip_text().strip()
            elif kind == "image":
                arg = self._clip_image_or_file()
                if not arg and tid == "gemini_vision":
                    arg = T.screenshot()
            elif kind == "shot":
                arg = T.screenshot()
            elif kind in ("file_audio", "file_any"):
                types = [("Audio/Video", "*.wav *.mp3 *.m4a *.ogg *.opus *.flac *.webm *.mp4 *.aac *.wma"), ("Todos", "*.*")] \
                    if kind == "file_audio" else [("Todos", "*.*")]
                arg = filedialog.askopenfilename(title=label, filetypes=types)
                if not arg:
                    return
            elif kind == "mic":
                return self._mic_toggle(tid)
            elif kind == "person":
                return self._person_dialog(tid)
            elif kind == "model":
                return self._or_model_dialog()
            else:
                arg = ""
        self.toast("%s: %s..." % (api, label[:40]))
        cfg = {"or_model": self.cfg.get("or_model")}
        self.bg(lambda: T.run_tool(tid, arg, cfg), lambda res: self._tool_done(tid, res, to_chat),
                lambda m: self._tool_err(api, m))

    def _tool_err(self, api, m):
        self.toast("%s: %s" % (api, m), False)
        if self.chat is not None and self.chat.alive():
            self.add_hist("ia", "%s falhou: %s" % (api, m), "erro")

    def _tool_done(self, tid, res, to_chat=None):
        if res.get("copy"):
            self.set_clip(res["copy"])
        if res.get("followup"):
            self.add_hist("user", res["followup"], "voz")
            self.ask_chat(res["followup"])
            return
        show_chat = to_chat if to_chat is not None else (self.chat is not None and self.chat.alive() and self.chat.visible())
        if res.get("chat", True):
            self.add_hist("ia", "**%s**\n%s" % (res["title"], res["text"]), res.get("model") or "")
        if show_chat:
            self.open_chat()
        else:
            self.card(res["title"], res["text"], res.get("copy"), res.get("model"))
        self.toast(res["title"][:40] + (" - copiado" if res.get("copy") else ""))

    def _clip_image_or_file(self):
        try:
            from PIL import ImageGrab
            d = ImageGrab.grabclipboard()
        except Exception:
            d = None
        if isinstance(d, list) and d:
            return d[0]
        if d is not None and hasattr(d, "save"):
            import tempfile
            p = os.path.join(tempfile.gettempdir(), "postit_clip_%d.png" % int(time.time()))
            d.save(p)
            return p
        t = self.clip_text().strip().strip('"')
        return t if t and os.path.isfile(t) else ""

    def _mic_toggle(self, tid):
        if self.mic.on:
            try:
                path = self.mic.stop()
            except Exception as e:
                self.toast(self._clean(e), False)
                return
            t = self._mic_tool or tid
            self._mic_tool = None
            self.toast("Transcrevendo...")
            self.bg(lambda: self.T.run_tool(t, path), lambda res: self._tool_done(t, res), lambda m: self.toast(m, False))
            return
        try:
            self.mic.start()
        except Exception as e:
            self.toast(self._clean(e), False)
            return
        self._mic_tool = tid
        hk = self.cfg["hotkeys"].get(tid, "")
        self.toast("Gravando... aperte %s de novo para parar" % hk)
        self.r.after(120000, lambda: self.mic.on and self._mic_tool == tid and self._mic_toggle(tid))  # teto 2 min

    def _person_dialog(self, tid):
        tl = _top(self.r, "Hunter.io - achar e-mail", 340, 190)
        ents = {}
        for i, (k, lab) in enumerate((("first", "Nome"), ("last", "Sobrenome"), ("domain", "Dominio (empresa.com)"))):
            tk.Label(tl, text=lab, bg=BG, fg=MUTED, font=FONT).grid(row=i, column=0, sticky="w", padx=10, pady=4)
            e = tk.Entry(tl, bg=CARD, fg=FG, insertbackground=FG, relief="flat", width=26)
            e.grid(row=i, column=1, padx=6, pady=4)
            ents[k] = e
        ents["first"].focus_set()

        def go(_e=None):
            v = {k: e.get().strip() for k, e in ents.items()}
            if not all(v.values()):
                return
            tl.destroy()
            self.tool(tid, (v["domain"], v["first"], v["last"]))
        tl.bind("<Return>", go)
        _btn(tl, "Buscar", go).grid(row=3, column=1, sticky="e", padx=6, pady=8)

    def _or_model_dialog(self):
        tl = _top(self.r, "OpenRouter - modelo", 380, 360)
        tk.Label(tl, text="Modelo gratis usado no atalho OpenRouter (e fallback):", bg=BG, fg=MUTED, font=FONT).pack(padx=10, pady=6)
        lb = tk.Listbox(tl, bg=CARD, fg=FG, selectbackground=GOLD, selectforeground=INK, relief="flat", font=MONO)
        lb.pack(fill="both", expand=True, padx=10)
        lb.insert("end", "(automatico)")
        msg = tk.Label(tl, text="Carregando lista...", bg=BG, fg=MUTED, font=FONT)
        msg.pack()

        def fill(models):
            if not lb.winfo_exists():
                return
            for m in models[:40]:
                lb.insert("end", m)
            msg.config(text="Atual: %s" % (self.cfg.get("or_model") or "automatico"))
        import lp_ai
        self.bg(lp_ai.openrouter_free_models, fill, lambda m: msg.config(text=m))

        def pick(_e=None):
            s = lb.curselection()
            if not s:
                return
            v = lb.get(s[0])
            self.cfg["or_model"] = "" if v.startswith("(") else v
            self.save()
            self.toast("OpenRouter: " + (self.cfg["or_model"] or "automatico"))
            tl.destroy()
        lb.bind("<Double-Button-1>", pick)
        _btn(tl, "Usar este", pick).pack(pady=6)

    # ------------------------------------------------------------ card de resultado
    def card(self, title, text, copy=None, model=None):
        tl = _top(self.r, "Post-it IA - " + title[:40], 420, 300)
        tk.Label(tl, text=title, bg=BG, fg=GOLD, font=FONT_B, anchor="w", wraplength=400).pack(fill="x", padx=10, pady=(8, 2))
        if model:
            tk.Label(tl, text="via " + model, bg=BG, fg=MUTED, font=("Segoe UI", 8), anchor="w").pack(fill="x", padx=10)
        t = tk.Text(tl, bg=CARD, fg=FG, relief="flat", wrap="word", font=FONT, height=10, padx=8, pady=6)
        t.insert("1.0", text)
        t.config(state="disabled")
        t.pack(fill="both", expand=True, padx=10, pady=6)
        row = tk.Frame(tl, bg=BG)
        row.pack(fill="x", padx=10, pady=(0, 8))
        _btn(row, "Copiar", lambda: (self.set_clip(copy or text), self.toast("Copiado!"))).pack(side="left")
        _btn(row, "Abrir no chat", lambda: (tl.destroy(), self.open_chat())).pack(side="left", padx=6)
        _btn(row, "Fechar", tl.destroy, fg=MUTED).pack(side="right")
        tl.after(180000, lambda: tl.winfo_exists() and tl.destroy())

    # ------------------------------------------------------------ timers e alarmes
    def add_timer(self, seconds, label="Timer", sound=None, repeat=2):
        seconds = max(1, int(float(seconds)))
        t = {"id": "%x" % int(time.time() * 1000), "label": label or "Timer", "end": time.time() + seconds,
             "sound": sound or "Alarm01.wav", "repeat": int(repeat or 2)}
        self.timers.append(t)
        self.toast("Timer: %s (%s)" % (t["label"], self._fmt(seconds)))
        self._timer_tick()
        return t

    @staticmethod
    def _fmt(s):
        s = int(max(0, s))
        return "%d:%02d:%02d" % (s // 3600, s // 60 % 60, s % 60) if s >= 3600 else "%d:%02d" % (s // 60, s % 60)

    def cancel_timers(self):
        n = len(self.timers)
        self.timers = []
        self.toast("%d timer(s) cancelado(s)" % n)

    def _timer_tick(self):
        if self._timer_job:
            try:
                self.r.after_cancel(self._timer_job)
            except Exception:
                pass
            self._timer_job = None
        now = time.time()
        for t in [x for x in self.timers if x["end"] <= now]:
            self.timers.remove(t)
            self.fire_alert(t["label"], t["sound"], t["repeat"])
        if self.timers:
            self._timer_job = self.r.after(1000, self._timer_tick)

    def _alarm_loop(self):
        try:
            now = time.strftime("%H:%M")
            day = time.strftime("%Y-%m-%d")
            for a in self.cfg.get("alarms") or []:
                if a.get("on", True) and a.get("time") == now and self._alarm_fired.get(a["id"]) != day:
                    self._alarm_fired[a["id"]] = day
                    self.fire_alert("Alarme %s - %s" % (a["time"], a.get("label") or ""), a.get("sound"), a.get("repeat", 3))
                    if a.get("once"):
                        a["on"] = False
                        self.save()
        except Exception:
            pass
        self.r.after(20000, self._alarm_loop)

    def add_alarm(self, hhmm, label="Alarme", sound=None, once=True):
        if not re.match(r"^\d{2}:\d{2}$", hhmm or ""):
            raise RuntimeError("horario invalido (use HH:MM)")
        a = {"id": "a%x" % int(time.time() * 1000), "time": hhmm, "label": label, "sound": sound or "Alarm03.wav",
             "repeat": 3, "once": once, "on": True}
        self.cfg.setdefault("alarms", []).append(a)
        self.save()
        return a

    def fire_alert(self, label, sound=None, repeat=2):
        stop = threading.Event()
        C.play_sound(sound, repeat, stop)
        self.notify("Post-it IA - alerta", label)
        C.log("alerta: %s" % label)
        try:
            import lp_queue
            lp_queue.log_done(self, "Timer/alarme", label)
        except Exception:
            pass
        tl = _top(self.r, "Alerta", 300, 120)
        tl.configure(bg=CARD, highlightthickness=2, highlightbackground=GOLD)
        tk.Label(tl, text="\u23F0 " + label, bg=CARD, fg=GOLD, font=("Segoe UI Semibold", 12), wraplength=280).pack(pady=(16, 6))

        def ok():
            stop.set()
            tl.destroy()
        _btn(tl, "OK", ok).pack(side="left", padx=30)
        _btn(tl, "+5 min", lambda: (ok(), self.add_timer(300, label, sound, repeat))).pack(side="right", padx=30)
        tl.after(120000, lambda: tl.winfo_exists() and ok())
        self.toast("\u23F0 " + label)

    def timer_dialog(self):
        tl = _top(self.r, "Novo timer / alarme", 360, 250)
        v_label = tk.StringVar(value="Timer")
        v_val = tk.StringVar(value="10")
        v_kind = tk.StringVar(value="min")
        v_sound = tk.StringVar(value="Alarm01.wav")
        v_rep = tk.StringVar(value="2")
        rows = [("Nome", tk.Entry(tl, textvariable=v_label, bg=CARD, fg=FG, insertbackground=FG, relief="flat")),
                ("Minutos ou HH:MM", tk.Entry(tl, textvariable=v_val, bg=CARD, fg=FG, insertbackground=FG, relief="flat")),
                ("Tipo", ttk.Combobox(tl, textvariable=v_kind, values=["min", "seg", "alarme (HH:MM)"], state="readonly", width=18)),
                ("Som", ttk.Combobox(tl, textvariable=v_sound, values=C.sound_list(), width=18)),
                ("Repetir som (x)", tk.Entry(tl, textvariable=v_rep, bg=CARD, fg=FG, insertbackground=FG, relief="flat"))]
        for i, (lab, w) in enumerate(rows):
            tk.Label(tl, text=lab, bg=BG, fg=MUTED, font=FONT).grid(row=i, column=0, sticky="w", padx=10, pady=4)
            w.grid(row=i, column=1, sticky="we", padx=8, pady=4)
        rows[1][1].focus_set()
        msg = tk.Label(tl, text="", bg=BG, fg=RED, font=FONT)
        msg.grid(row=6, column=0, columnspan=2)

        def go(_e=None):
            try:
                val = v_val.get().strip()
                rep = int(v_rep.get() or 2)
                if v_kind.get().startswith("alarme") or ":" in val:
                    h, m = val.split(":")
                    a = self.add_alarm("%02d:%02d" % (int(h), int(m)), v_label.get(), v_sound.get())
                    self.toast("Alarme %s criado" % a["time"])
                else:
                    secs = float(val.replace(",", ".")) * (1 if v_kind.get() == "seg" else 60)
                    self.add_timer(secs, v_label.get(), v_sound.get(), rep)
                tl.destroy()
            except Exception as e:
                msg.config(text="Valor invalido: %s" % type(e).__name__)
        tl.bind("<Return>", go)
        row = tk.Frame(tl, bg=BG)
        row.grid(row=5, column=0, columnspan=2, pady=8)
        _btn(row, "\u25B6 Ouvir som", lambda: C.play_sound(v_sound.get(), 1)).pack(side="left", padx=4)
        _btn(row, "Criar", go).pack(side="left", padx=4)

    # ------------------------------------------------------------ Deezer (lp_deezer, processo separado e preguicoso)
    def _dz(self):
        if self.deezer is None:
            import lp_deezer
            d = self.cfg.get("deezer") or {}
            self.deezer = lp_deezer.DeezerHost(data_dir=DIR, url=d.get("url"), width=d.get("width", 400),
                                               height=d.get("height", 640), unload_min=d.get("unload_min", 0))
        return self.deezer

    def deezer_cmd(self, cmd, done=None):
        names = {"toggle": "toggle", "open": "show", "show": "show", "hide": "hide", "play": "play", "pause": "pause",
                 "play_pause": "play_pause", "next": "next_track", "prev": "prev_track", "unload": "quit", "quit": "quit"}
        if cmd == "ram":
            def ram():
                dz = self._dz()
                return "Deezer: %.0f MB de RAM (%s)" % (dz.ram_mb(), "rodando" if dz.running() else "descarregado")
            self.bg(ram, done or (lambda t: self.toast(t)), lambda m: self.toast("Deezer: " + m, False))
            return
        meth = names.get(cmd)
        if not meth:
            self.toast("Deezer: comando %s?" % cmd, False)
            return

        def run():
            r = getattr(self._dz(), meth)()
            return r
        txt = {"show": "Deezer aberto", "toggle": "Deezer", "hide": "Deezer oculto (musica segue)", "play": "Deezer: play",
               "pause": "Deezer: pause", "play_pause": "Deezer: play/pause", "next_track": "Deezer: proxima",
               "prev_track": "Deezer: anterior", "quit": "Deezer descarregado"}[meth]
        self.bg(run, done or (lambda r: self.toast(txt)), lambda m: self.toast("Deezer: " + m, False))
        return txt

    # ------------------------------------------------------------ macros / clicker (lp_macro)
    def _init_macro(self):
        try:
            import lp_macro as M
        except Exception as e:
            C.log("lp_macro indisponivel: %s" % type(e).__name__)
            return
        self.M = M
        self.clicker = M.get_clicker()
        self.macro = M.get_engine(os.path.join(DIR, "macros.json"))
        ck = self.cfg.get("clicker") or {}
        try:
            fixed = ck.get("mode") == "fixed"
            self.clicker.configure(button=ck.get("button", "left"), interval_ms=ck.get("interval_ms", 100),
                                   count=ck.get("count", 0), x=ck.get("x") if fixed else None, y=ck.get("y") if fixed else None)
        except Exception:
            pass
        # Vanguard/LoL: nunca automatiza com o jogo em primeiro plano
        orig_start = self.clicker.start

        def guarded_start():
            if C.game_blocked():
                self.ui(self.toast, "LoL em primeiro plano: auto clicker bloqueado (Vanguard)", False)
                return False
            try:
                M.set_dpi_awareness(True, scope="thread")
            except Exception:
                pass
            return orig_start()
        self.clicker.start = guarded_start
        orig_play = self.macro.player.play

        def guarded_play(*a, **k):
            if C.game_blocked():
                self.ui(self.toast, "LoL em primeiro plano: macro bloqueada (Vanguard)", False)
                return False
            return orig_play(*a, **k)
        self.macro.player.play = guarded_play

        # LoL veio pra frente NO MEIO da execucao: para na hora (Vanguard)
        orig_click = self.clicker.click_fn

        def safe_click(*a, **k):
            if C.game_blocked():
                self.clicker.stop()
                self.ui(self.toast, "LoL em primeiro plano: auto clicker parado (Vanguard)", False)
                return None
            return orig_click(*a, **k)
        self.clicker.click_fn = safe_click
        orig_send = self.macro.player.send_fn

        def safe_send(ev):
            if C.game_blocked():
                self.macro.player.stop()
                self.ui(self.toast, "LoL em primeiro plano: macro parada (Vanguard)", False)
                return None
            return orig_send(ev)
        self.macro.player.send_fn = safe_send
        self.macro.stop_combo = self.cfg["hotkeys"].get("macro_rec", "Ctrl+Alt+F9")

    def clicker_toggle(self):
        if not self.macro and not getattr(self, "clicker", None):
            return self.toast("Auto clicker indisponivel", False)
        running = self.clicker.is_running()
        if running:
            self.clicker.stop()
            self.toast("Auto clicker parado")
        else:
            if self.clicker.start() is not False:
                self.toast("Auto clicker ligado (%s ou %s para parar)" % (self.cfg["hotkeys"].get("clicker"),
                                                                          self.cfg["hotkeys"].get("panic")))

    def panic(self, silent=False):
        n = 0
        try:
            n = self.M.emergency_stop()
        except Exception:
            pass
        C.log("PARADA DE EMERGENCIA (%d parados)" % n)
        if not silent:
            self.ui(self.toast, "PARADA DE EMERGENCIA: %d parado(s)" % n, False)

    def macro_rec(self):
        if not self.macro:
            return self.toast("Macros indisponiveis", False)
        self.macro.stop_combo = self.cfg["hotkeys"].get("macro_rec", "Ctrl+Alt+F9")
        try:
            r = self.macro.toggle_record()
        except Exception as e:
            return self.toast("Gravacao: %s" % self._clean(e), False)
        if isinstance(r, dict):
            self.toast("Macro '%s' salva (%d eventos)" % (r["name"], len(r.get("events") or [])))
        else:
            self.toast("Gravando macro... %s para parar" % self.macro.stop_combo)

    def macro_play(self, name=None):
        if not self.macro:
            return self.toast("Macros indisponiveis", False)
        ok = self.macro.play(name) if name else self.macro.play_last()
        if ok:
            try:
                import lp_queue
                lp_queue.log_done(self, "Macro", name or self.macro.last_name or "ultima")
            except Exception:
                pass
        self.toast(("Rodando macro %s" % (name or self.macro.last_name or "")) if ok else "Macro nao encontrada", bool(ok))
        return ok

    def macro_last(self):
        return self.macro_play(None)

    # ------------------------------------------------------------ popups uteis
    def clip_popup(self):
        items = list(getattr(getattr(self.app, "clips", None), "items", []) or [])
        cur = self.clip_text()
        if cur and cur not in items:
            items.insert(0, cur)
        tl = _top(self.r, "Clipboard", 380, 300)
        tk.Label(tl, text="Historico do clipboard (Enter/duplo clique copia)", bg=BG, fg=MUTED, font=FONT).pack(pady=4)
        lb = tk.Listbox(tl, bg=CARD, fg=FG, selectbackground=GOLD, selectforeground=INK, relief="flat", font=FONT)
        lb.pack(fill="both", expand=True, padx=8, pady=(0, 8))
        for it in items[:30]:
            lb.insert("end", " ".join(str(it).split())[:90])
        lb.focus_set()
        if items:
            lb.selection_set(0)

        def pick(_e=None):
            s = lb.curselection()
            if s:
                self.set_clip(items[s[0]])
                self.toast("Copiado!")
                tl.destroy()
        lb.bind("<Return>", pick)
        lb.bind("<Double-Button-1>", pick)

    def add_note(self, text):
        with open(NOTES_PATH, "a", encoding="utf-8") as f:
            f.write("- [%s] %s\n" % (time.strftime("%d/%m %H:%M"), text.strip()))
        return "Nota salva"

    def note_popup(self):
        tl = _top(self.r, "Nota rapida", 380, 280)
        e = tk.Entry(tl, bg=CARD, fg=FG, insertbackground=FG, relief="flat", font=FONT)
        e.pack(fill="x", padx=8, pady=8, ipady=4)
        e.focus_set()
        t = tk.Text(tl, bg=BG2, fg=MUTED, relief="flat", font=FONT, height=10, wrap="word")
        t.pack(fill="both", expand=True, padx=8, pady=(0, 8))
        try:
            with open(NOTES_PATH, encoding="utf-8") as f:
                t.insert("1.0", "".join(f.readlines()[-15:][::-1]))
        except OSError:
            t.insert("1.0", "(sem notas ainda) - Enter salva")
        t.config(state="disabled")

        def go(_e=None):
            v = e.get().strip()
            if v:
                self.add_note(v)
                self.toast("Nota salva")
                tl.destroy()
        e.bind("<Return>", go)
        _btn(tl, "Abrir arquivo", lambda: os.startfile(NOTES_PATH) if os.path.exists(NOTES_PATH) else None, fg=MUTED).pack(pady=(0, 6))

    def launcher(self):
        T = self.T
        tl = _top(self.r, "Lancador", 420, 320, y=120, x=(self.r.winfo_screenwidth() - 420) // 2)
        tk.Label(tl, text="App, pasta, site ou '?' pergunta  |  'g ' Google  |  '> ' comando p/ IA", bg=BG, fg=MUTED,
                 font=("Segoe UI", 8)).pack(pady=(6, 0))
        e = tk.Entry(tl, bg=CARD, fg=FG, insertbackground=FG, relief="flat", font=("Segoe UI", 12))
        e.pack(fill="x", padx=8, pady=6, ipady=4)
        e.focus_force()
        lb = tk.Listbox(tl, bg=CARD, fg=FG, selectbackground=GOLD, selectforeground=INK, relief="flat", font=FONT)
        lb.pack(fill="both", expand=True, padx=8, pady=(0, 8))
        sites = dict((self.app.cfg.get("sites") or {}))
        base = [("app", k) for k in T.APPS] + [("pasta", k) for k in T.FOLDERS] + [("site", k) for k in sites]
        try:
            base += [("menu", k) for k in T._sm().keys()]
        except Exception:
            pass
        cur = []

        def refresh(_e=None):
            q = T._norm(e.get())
            lb.delete(0, "end")
            cur.clear()
            if not q or q[0] in "?>" or q.startswith("g "):
                return
            hits = [b for b in base if q in T._norm(b[1])]
            hits.sort(key=lambda b: (not T._norm(b[1]).startswith(q), len(b[1])))
            for kind, name in hits[:12]:
                cur.append((kind, name))
                lb.insert("end", "%-6s %s" % (kind, name))
            if cur:
                lb.selection_set(0)

        def go(_e=None):
            raw = e.get().strip()
            tl.destroy()
            if not raw:
                return
            try:
                if raw.startswith("?") or raw.startswith(">"):
                    self.open_chat()
                    self.ask_chat(raw[1:].strip())
                    return
                if raw.lower().startswith("g "):
                    import urllib.parse
                    T.open_url("https://www.google.com/search?q=" + urllib.parse.quote(raw[2:]))
                    return
                s = lb.curselection() if lb.winfo_exists() else ()
                kind, name = cur[s[0]] if (cur and s) else (cur[0] if cur else (None, raw))
                if kind == "pasta":
                    T.open_folder(name)
                elif kind == "site":
                    T.open_url(sites[name])
                elif kind in ("app", "menu"):
                    T.open_app(name)
                elif re.search(r"\.\w{2,}(/|$)", raw) and " " not in raw:
                    T.open_url(raw)
                else:
                    self.open_chat()
                    self.ask_chat(raw)
            except Exception as ex:
                self.toast(self._clean(ex), False)
        e.bind("<KeyRelease>", lambda ev: ev.keysym not in ("Down", "Up", "Return") and refresh())
        e.bind("<Return>", go)
        e.bind("<Down>", lambda ev: (lb.focus_set(), lb.selection_clear(0, "end"), lb.selection_set(0)))
        lb.bind("<Return>", go)
        lb.bind("<Double-Button-1>", go)

    def stats_popup(self):
        tl = _top(self.r, "Sistema", 380, 210)
        lab = tk.Label(tl, text="...", bg=BG, fg=FG, font=MONO, justify="left", anchor="nw", wraplength=360)
        lab.pack(fill="both", expand=True, padx=10, pady=10)
        row = tk.Frame(tl, bg=BG)
        row.pack(fill="x", padx=10, pady=(0, 8))
        if hasattr(self.app, "free_ram"):
            _btn(row, "Liberar RAM", self.app.free_ram).pack(side="left")
        _btn(row, "Fechar", tl.destroy, fg=MUTED).pack(side="right")

        def upd():
            if not tl.winfo_exists():
                return
            self.bg(lambda: C.sysinfo_text(C.sysinfo(6)), lambda s: tl.winfo_exists() and lab.config(text=s))
            tl.after(3000, upd)
        upd()

    def shot_to_chat(self):
        try:
            p = self.T.screenshot()
        except Exception as e:
            return self.toast(self._clean(e), False)
        ch = self.open_chat()
        ch.attach(p)
        self.toast("Print anexado no chat")

    # ------------------------------------------------------------ canal de teste (POSTIT_PLUS_TEST=1)
    def _test_poll(self):
        pin, pout = os.path.join(DIR, "lp_test_in.txt"), os.path.join(DIR, "lp_test_out.txt")
        try:
            if os.path.exists(pin):
                with open(pin, encoding="utf-8-sig") as f:
                    lines = [l.strip() for l in f if l.strip()]
                os.remove(pin)
                for ln in lines:
                    cmd, _, rest = ln.partition(" ")
                    try:
                        out = self._test_cmd(cmd, rest)
                    except Exception as e:
                        out = "ERR %s" % self._clean(e)
                    with open(pout, "a", encoding="utf-8") as f:
                        f.write("%s | %s -> %s\n" % (time.strftime("%H:%M:%S"), ln[:80], out))
        except Exception as e:
            C.log("test poll: %s" % type(e).__name__)
        self.r.after(700, self._test_poll)

    def _test_cmd(self, cmd, rest):
        if cmd == "action":
            self.run_action(rest)
            return "ok"
        if cmd == "chat":
            self.open_chat()
            self.add_hist("user", rest)
            self.ask_chat(rest)
            return "sent"
        if cmd == "chatatt":
            path, _, text = rest.partition("|")
            ch = self.open_chat()
            self.add_hist("user", text + " [" + os.path.basename(path) + "]")
            self.ask_chat(text, [path])
            return "sent"
        if cmd == "tool":
            tid, _, arg = rest.partition(" ")
            self.tool(tid, arg or None, to_chat=True)
            return "started"
        if cmd == "remap":
            aid, _, combo = rest.partition(" ")
            self.cfg["hotkeys"][aid] = combo
            self.save()
            f = self.apply_hotkeys()
            return "applied; failed=%s active=%s" % (f.get(aid), self.hotkeys.active.get(aid))
        if cmd == "timer":
            self.add_timer(float(rest or 3), "Teste", "Alarm01.wav", 1)
            return "timer %ss" % rest
        if cmd == "collapse":
            self.app.collapse()
            return "ok"
        if cmd == "expand":
            self.app.expand()
            return "ok"
        if cmd == "show":
            self.show_window()
            return "ok"
        if cmd == "hide":
            self.hide_window()
            return "ok"
        if cmd == "state":
            r = self.r
            last = [("%s[%s]: %s" % (m["role"], m.get("meta", ""), m["text"][:160].replace("\n", " "))) for m in self.history[-int(rest or 4):]]
            return json.dumps({"tray": bool(self.tray and getattr(self.tray, "visible", False)), "hidden": self.hidden(),
                               "state": r.state(), "geom": r.geometry(), "collapsed": self.app.collapsed,
                               "mini": self.cfg.get("mini"), "hotkeys": len(self.hotkeys.active), "failed": self.hk_failed,
                               "timers": len(self.timers), "chat_open": bool(self.chat and self.chat.alive() and self.chat.visible()),
                               "deezer": (self.deezer.status() if self.deezer else None), "last": last}, ensure_ascii=False, default=str)
        if cmd == "queue":
            w = self.open_queue()
            import lp_queue
            return json.dumps([(i["kind"], i["status"]) for i in lp_queue.items(self)], ensure_ascii=False)
        if cmd == "py":     # leitura de estado apenas
            return repr(eval(rest, {"lp": self, "C": C}))[:400]
        return "?"

    # ------------------------------------------------------------ configuracoes
    def open_settings(self, tab=None):
        if self.settings is not None and self.settings.winfo_exists():
            self.settings.deiconify()
            self.settings.lift()
            self.settings.focus_force()
            return
        import lp_settings
        self.settings = lp_settings.build(self, tab)


_RAM_STATUS = None   # postit_hud.ram_status (preenchido no install)

# ====================================================================== install
def install(App):
    global _RAM_STATUS
    _RAM_STATUS = getattr(sys.modules.get(App.__module__), "ram_status", None)
    orig_init = App.__init__
    orig_keep = App._keep_visible
    orig_close = App.close
    orig_collapse = App.collapse
    orig_expand = App.expand
    orig_hover = getattr(App, "_hover_step", None)
    orig_refresh = getattr(App, "_nb_refresh_compact", None)

    def init(self):
        self._lp_hidden = False
        orig_init(self)
        try:
            self.lp = PostitIA(self)
            if self.lp.cfg.get("start_in_tray", True) and not getattr(self, "game_on", False):
                self.r.after(1500, self.lp.hide_window)
            if self.lp.cfg.get("mini"):
                self.r.after(900, self.lp.apply_mini)
        except Exception:
            C.log("PostitIA falhou ao iniciar: " + traceback.format_exc()[-1500:])
            self.lp = None

    def keep_visible(self):
        if getattr(self, "_lp_hidden", False):
            try:
                if self.r.state() == "normal" and self.r.winfo_viewable():
                    self._lp_hidden = False          # alguem (PowerToys Ctrl+Alt+P) reexibiu
                elif getattr(self, "game_on", False):
                    self._lp_hidden = False          # Modo Game: nunca some
                else:
                    return
            except tk.TclError:
                return
        orig_keep(self)

    def close(self):
        lp = getattr(self, "lp", None)
        if lp is not None and not getattr(self, "_lp_quitting", False):
            self._lp_quitting = True
            try:
                lp.quit()
                return
            except Exception:
                pass
        orig_close(self)

    def collapse(self, *a, **k):
        r = orig_collapse(self, *a, **k)
        lp = getattr(self, "lp", None)
        if lp is not None and lp.cfg.get("mini"):
            self.r.after(400, lp.apply_mini)
        return r

    def expand(self, *a, **k):
        lp = getattr(self, "lp", None)
        if lp is not None and lp._mini is not None:
            lp._mini[0].pack_forget()
            if lp.cfg.get("mini") and self.collapsed:
                # o expand original calcula a posicao pela pilula grande
                self._cpos = (self.r.winfo_x() + 92 - 176, self.r.winfo_y())
        return orig_expand(self, *a, **k)

    def hover_step(self):
        if getattr(self, "_lp_hidden", False):
            return
        return orig_hover(self)

    def refresh_compact(self):
        orig_refresh(self)
        lp = getattr(self, "lp", None)
        if lp is not None:
            lp.refresh_mini()

    # Na bandeja: nada de ping.exe a cada 15 s nem leitura de janela ativa (CPU/rede zero escondido)
    orig_ctx = getattr(App, "refresh_ctx", None)
    orig_pm = getattr(App, "_ping_measure", None)

    def refresh_ctx(self):
        if getattr(self, "_lp_hidden", False):
            return None
        return orig_ctx(self)

    def ping_measure(self):
        if getattr(self, "_lp_hidden", False) and not getattr(self, "_ping_toast", False):
            return getattr(self, "_lp_last_ping", "")
        out = orig_pm(self)
        self._lp_last_ping = out
        return out
    if orig_ctx is not None:
        App.refresh_ctx = refresh_ctx
    if orig_pm is not None:
        App._ping_measure = ping_measure

    App.__init__ = init
    App._keep_visible = keep_visible
    App.close = close
    App.collapse = collapse
    App.expand = expand
    if orig_hover is not None:
        App._hover_step = hover_step
    if orig_refresh is not None:
        App._nb_refresh_compact = refresh_compact
