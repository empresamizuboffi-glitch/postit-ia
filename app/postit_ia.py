# -*- coding: utf-8 -*-
"""Post-it IA - nota flutuante sempre visivel com chat de IA, timers, fila de tarefas e atalhos.
Usa so APIs com plano gratis; cada pessoa coloca as proprias chaves no assistente da primeira execucao."""
import ctypes
import os
import sys
import time
import tkinter as tk
import webbrowser

DIR = os.path.dirname(os.path.abspath(__file__))
if DIR not in sys.path:
    sys.path.insert(0, DIR)
try:
    import make_icons
    make_icons.ensure()
except Exception:
    pass
NOTES = os.path.join(DIR, "notas.txt")

BG = "#0a0a0c"; CARD = "#141417"; GOLD = "#E5E7EB"; FG = "#f1f5f9"; MUTED = "#8a8f9c"; ACC = "#facc15"


class _MEM(ctypes.Structure):
    _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong), ("ullTotalPhys", ctypes.c_ulonglong),
                ("ullAvailPhys", ctypes.c_ulonglong), ("ullTotalPageFile", ctypes.c_ulonglong),
                ("ullAvailPageFile", ctypes.c_ulonglong), ("ullTotalVirtual", ctypes.c_ulonglong),
                ("ullAvailVirtual", ctypes.c_ulonglong), ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]


def ram_status():
    """-> (uso %, livre bytes, total bytes)."""
    m = _MEM()
    m.dwLength = ctypes.sizeof(_MEM)
    try:
        ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
    except Exception:
        return (0, 0, 0)
    return (m.dwMemoryLoad, m.ullAvailPhys, m.ullTotalPhys)


class App:
    W, H = 250, 300

    def __init__(self):
        r = self.r = tk.Tk()
        r.title("Post-it IA")
        r.overrideredirect(True)
        r.attributes("-topmost", True)
        r.configure(bg=BG)
        sw = r.winfo_screenwidth()
        self.collapsed = False
        self.game_on = False
        self._anim = False
        self._cpos = (sw - self.W - 24, 60)
        r.geometry("%dx%d+%d+%d" % (self.W, self.H, sw - self.W - 24, 60))
        # ---- janela aberta
        self.full = tk.Frame(r, bg=BG, highlightthickness=1, highlightbackground="#2c2c33")
        hd = tk.Frame(self.full, bg=CARD)
        hd.pack(fill="x")
        t = tk.Label(hd, text="POST-IT IA", bg=CARD, fg=GOLD, font=("Segoe UI Semibold", 10))
        t.pack(side="left", padx=8, pady=4)
        for txt, cmd in (("\u00d7", self._to_tray), ("\u2013", self.collapse)):
            b = tk.Label(hd, text=txt, bg=CARD, fg=MUTED, font=("Segoe UI", 11), cursor="hand2", padx=6)
            b.pack(side="right")
            b.bind("<Button-1>", lambda e, c=cmd: c())
        for w in (hd, t):
            w.bind("<ButtonPress-1>", self._pill_press)
            w.bind("<B1-Motion>", self._pill_move)
            w.bind("<ButtonRelease-1>", self._pill_release)
        self.notes = tk.Text(self.full, bg=BG, fg=FG, insertbackground=FG, relief="flat", wrap="word",
                             font=("Segoe UI", 9), height=6, padx=6, pady=4)
        self.notes.pack(fill="both", expand=True, padx=4, pady=(4, 2))
        try:
            with open(NOTES, encoding="utf-8") as f:
                self.notes.insert("1.0", f.read())
        except OSError:
            self.notes.insert("1.0", "Suas notas aqui...")
        self.notes.bind("<KeyRelease>", lambda e: self._save_notes_later())
        grid = tk.Frame(self.full, bg=BG)
        grid.pack(fill="x", padx=4, pady=4)
        btns = (("Chat IA", lambda: self._lp("open_chat")), ("Fila", lambda: self._lp("open_queue")),
                ("Timer", lambda: self._lp("timer_dialog")), ("Nota", lambda: self._lp("note_popup")),
                ("Lancador", lambda: self._lp("launcher")), ("Print", lambda: self._lp("shot_to_chat")),
                ("Sistema", lambda: self._lp("stats_popup")), ("Config", lambda: self._lp("open_settings")))
        for i, (txt, cmd) in enumerate(btns):
            b = tk.Label(grid, text=txt, bg=CARD, fg=GOLD, font=("Segoe UI Semibold", 8), cursor="hand2", pady=5)
            b.grid(row=i // 4, column=i % 4, sticky="ew", padx=2, pady=2)
            b.bind("<Button-1>", lambda e, c=cmd: c())
        for c in range(4):
            grid.columnconfigure(c, weight=1)
        self.toast_lbl = tk.Label(self.full, text="", bg=BG, fg=MUTED, font=("Segoe UI", 8), anchor="w")
        self.toast_lbl.pack(fill="x", padx=6, pady=(0, 4))
        # ---- pilula (recolhido)
        self.pill = tk.Frame(r, bg=BG, highlightthickness=1, highlightbackground=GOLD, cursor="hand2")
        pl = tk.Label(self.pill, text="  Post-it IA  \u25B8", bg=BG, fg=GOLD, font=("Segoe UI Semibold", 10), pady=8)
        pl.pack(fill="both", expand=True)
        for w in (self.pill, pl):
            w.bind("<ButtonPress-1>", self._pill_press)
            w.bind("<B1-Motion>", self._pill_move)
            w.bind("<ButtonRelease-1>", self._pill_release)
        self.full.pack(fill="both", expand=True)
        self._drag = None
        self._toast_job = None
        self._save_job = None
        r.after(2000, self._tick)
        r.after(1500, self._first_run)

    # ------------------------------------------------ util
    def _lp(self, name):
        lp = getattr(self, "lp", None)
        if lp is None:
            return self.toast("Recursos indisponiveis (veja postit_ia.log)", False)
        return getattr(lp, name)()

    def toast(self, msg, ok=True):
        try:
            self.toast_lbl.config(text=str(msg)[:60], fg=MUTED if ok else "#f87171")
            if self._toast_job:
                self.r.after_cancel(self._toast_job)
            self._toast_job = self.r.after(4000, lambda: self.toast_lbl.config(text=""))
        except Exception:
            pass

    def free_ram(self):
        return ram_status()[1]

    def _save_notes_later(self):
        if self._save_job:
            self.r.after_cancel(self._save_job)
        self._save_job = self.r.after(800, self._save_notes)

    def _save_notes(self):
        try:
            with open(NOTES, "w", encoding="utf-8") as f:
                f.write(self.notes.get("1.0", "end-1c"))
        except OSError:
            pass

    def _tick(self):
        try:
            self._keep_visible()
            self.r.after(2000, self._tick)
        except tk.TclError:
            pass

    def _keep_visible(self):
        try:
            if self.r.state() == "normal":
                self.r.attributes("-topmost", True)
        except tk.TclError:
            pass

    def _to_tray(self):
        lp = getattr(self, "lp", None)
        if lp is not None and lp.tray is not None:
            lp.hide_window()
            lp.notify("Post-it IA", "Continuo aqui na bandeja (perto do relogio).")
        else:
            self.collapse()

    # ------------------------------------------------ arrastar / recolher
    def _pill_press(self, e):
        self._drag = (e.x_root, e.y_root, self.r.winfo_x(), self.r.winfo_y(), False)

    def _pill_move(self, e):
        if not self._drag:
            return
        x0, y0, wx, wy, _m = self._drag
        dx, dy = e.x_root - x0, e.y_root - y0
        if abs(dx) + abs(dy) > 3:
            self._drag = (x0, y0, wx, wy, True)
            self.r.geometry("+%d+%d" % (wx + dx, wy + dy))

    def _pill_release(self, e):
        moved = self._drag and self._drag[4]
        self._drag = None
        if not moved and self.collapsed:
            self.expand()

    def collapse(self, *a, **k):
        if self.collapsed:
            return
        self._save_notes()
        self.collapsed = True
        x = self.r.winfo_x() + self.W - 176
        self.full.pack_forget()
        self.pill.pack(anchor="ne", fill="both", expand=True)
        self.r.geometry("176x40+%d+%d" % (x, self.r.winfo_y()))
        self._cpos = (x, self.r.winfo_y())

    def expand(self, *a, **k):
        if not self.collapsed:
            return
        self.collapsed = False
        x = self.r.winfo_x() + self.r.winfo_width() - self.W
        for w in self.r.pack_slaves():
            w.pack_forget()
        self.full.pack(fill="both", expand=True)
        self.r.geometry("%dx%d+%d+%d" % (self.W, self.H, max(0, x), self.r.winfo_y()))

    def close(self):
        self._save_notes()
        try:
            self.r.destroy()
        except Exception:
            pass

    # ------------------------------------------------ primeira execucao
    def _first_run(self):
        try:
            import ai_router as R
            e = R.env()
        except Exception:
            e = {}
        if not any(e.get(k) for k in ("GEMINI_API_KEY", "GROQ_API_KEY", "OPENROUTER_API_KEY")):
            Wizard(self)


# Chaves gratis: (variavel, nome, link, para que serve, obrigatoria?)
FREE_APIS = [
    ("GEMINI_API_KEY", "Google Gemini (AI Studio)", "https://aistudio.google.com/apikey", "chat principal, imagens, resumo e traducao", True),
    ("GROQ_API_KEY", "Groq", "https://console.groq.com/keys", "chat rapido e comando de voz (Whisper)", False),
    ("OPENROUTER_API_KEY", "OpenRouter (modelos :free)", "https://openrouter.ai/keys", "chat reserva com modelos gratis", False),
    ("TAVILY_API_KEY", "Tavily", "https://app.tavily.com/home", "pesquisa na web (1.000 creditos/mes gratis)", False),
    ("EXA_API_KEY", "Exa", "https://dashboard.exa.ai/api-keys", "busca profunda (US$ 10/mes gratis)", False),
    ("FIRECRAWL_API_KEY", "Firecrawl", "https://www.firecrawl.dev/app/api-keys", "ler paginas da web (1.000 creditos/mes)", False),
    ("HUNTER_API_KEY", "Hunter.io", "https://hunter.io/api-keys", "achar/verificar e-mails (plano Free)", False),
    ("CLOUDINARY_URL", "Cloudinary", "https://console.cloudinary.com/settings/api-keys", "subir imagem e gerar link (plano Free; cole a CLOUDINARY_URL)", False),
]


class Wizard:
    def __init__(self, app):
        self.app = app
        tl = self.tl = tk.Toplevel(app.r)
        tl.title("Post-it IA - primeira configuracao")
        tl.configure(bg=BG)
        tl.attributes("-topmost", True)
        sw, sh = tl.winfo_screenwidth(), tl.winfo_screenheight()
        tl.geometry("620x560+%d+%d" % ((sw - 620) // 2, max(10, (sh - 560) // 2)))
        tk.Label(tl, text="Bem-vindo ao Post-it IA", bg=BG, fg=GOLD, font=("Segoe UI Semibold", 13)).pack(anchor="w", padx=14, pady=(12, 2))
        tk.Label(tl, text="Cole as suas chaves gratis. So a do Gemini (ou Groq/OpenRouter) e necessaria para o chat; as outras "
                          "ligam ferramentas extras. As chaves ficam so neste PC (pasta .secrets do app).",
                 bg=BG, fg=MUTED, font=("Segoe UI", 9), wraplength=590, justify="left").pack(anchor="w", padx=14)
        box = tk.Frame(tl, bg=BG)
        box.pack(fill="both", expand=True, padx=14, pady=8)
        self.vars = {}
        for i, (var, name, url, what, req) in enumerate(FREE_APIS):
            tk.Label(box, text=name + (" *" if req else ""), bg=BG, fg=FG, font=("Segoe UI Semibold", 9)).grid(row=i * 2, column=0, sticky="w", pady=(6, 0))
            ln = tk.Label(box, text="pegar chave gratis", bg=BG, fg="#93c5fd", cursor="hand2", font=("Segoe UI", 8, "underline"))
            ln.grid(row=i * 2, column=1, sticky="e", pady=(6, 0))
            ln.bind("<Button-1>", lambda e, u=url: webbrowser.open(u))
            v = tk.StringVar()
            self.vars[var] = v
            tk.Entry(box, textvariable=v, show="\u2022", bg=CARD, fg=FG, insertbackground=FG, relief="flat", width=52).grid(row=i * 2 + 1, column=0, sticky="w")
            tk.Label(box, text=what, bg=BG, fg=MUTED, font=("Segoe UI", 8)).grid(row=i * 2 + 1, column=1, sticky="w", padx=6)
        self.msg = tk.Label(tl, text="", bg=BG, fg=MUTED, font=("Segoe UI", 9))
        self.msg.pack(anchor="w", padx=14)
        row = tk.Frame(tl, bg=BG)
        row.pack(fill="x", padx=14, pady=10)
        tk.Button(row, text="Salvar e comecar", command=self.save, bg=ACC, fg=BG, relief="flat", padx=10).pack(side="right")
        tk.Button(row, text="Depois", command=tl.destroy, bg=CARD, fg=FG, relief="flat", padx=10).pack(side="right", padx=6)

    def save(self):
        vals = {k: v.get().strip() for k, v in self.vars.items() if v.get().strip()}
        if not any(vals.get(k) for k in ("GEMINI_API_KEY", "GROQ_API_KEY", "OPENROUTER_API_KEY")):
            return self.msg.config(text="Coloque pelo menos a chave do Gemini, Groq ou OpenRouter.", fg="#f87171")
        try:
            import lp_settings
            for k, v in vals.items():
                lp_settings.write_override(k, v)
            import ai_router as R
            R.reload()
        except Exception as e:
            return self.msg.config(text="Nao salvei: %s" % type(e).__name__, fg="#f87171")
        self.tl.destroy()
        self.app.toast("Chaves salvas! Abra o Chat IA.")


try:
    import lp_ui
    lp_ui.install(App)
except Exception:
    import traceback
    try:
        with open(os.path.join(DIR, "postit_ia.log"), "a", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + traceback.format_exc() + "\n")
    except OSError:
        pass


if __name__ == "__main__":
    App().r.mainloop()
