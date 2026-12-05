# -*- coding: utf-8 -*-
"""Fila de tarefas: timers, alarmes, macros, clicker, aprovacoes pendentes e o que foi feito."""
import collections
import time

import tkinter as tk
from tkinter import ttk

ST_SCHED, ST_PEND, ST_DONE = "Agendado", "Pendente", "Feito"


def _done_log(lp):
    d = getattr(lp, "_qdone", None)
    if d is None:
        d = lp._qdone = collections.deque(maxlen=40)
    return d


def log_done(lp, kind, desc):
    """Registra algo concluido (timer tocou, busca feita, macro rodou, aprovacao respondida)."""
    try:
        _done_log(lp).appendleft({"kind": kind, "desc": str(desc)[:120], "ts": time.time()})
    except Exception:
        pass


def _fmt_left(s):
    s = int(max(0, s))
    return "%d:%02d:%02d" % (s // 3600, s // 60 % 60, s % 60) if s >= 3600 else "%d:%02d" % (s // 60, s % 60)


def items(lp):
    """-> lista de dicts {key, kind, desc, status, when, cancel(callable|None)}. Puro (testavel com lp falso)."""
    out = []
    now = time.time()
    for t in list(getattr(lp, "timers", []) or []):
        def cancel(t=t):
            try:
                lp.timers.remove(t)
            except ValueError:
                pass
        out.append({"key": "t:" + str(t.get("id")), "kind": "Timer", "desc": t.get("label") or "Timer",
                    "status": ST_SCHED, "when": "faltam " + _fmt_left(t.get("end", now) - now), "cancel": cancel})
    for a in list((getattr(lp, "cfg", {}) or {}).get("alarms") or []):
        on = a.get("on", True)
        if not on and not a.get("once"):
            continue

        def cancel(a=a):
            a["on"] = False
            try:
                lp.save()
            except Exception:
                pass
        out.append({"key": "a:" + str(a.get("id")), "kind": "Alarme", "desc": a.get("label") or "Alarme",
                    "status": ST_SCHED if on else ST_DONE, "when": a.get("time", ""), "cancel": cancel if on else None})
    ck = getattr(lp, "clicker", None)
    try:
        if ck is not None and ck.is_running():
            out.append({"key": "clicker", "kind": "Auto clicker", "desc": "rodando", "status": ST_PEND, "when": "agora",
                        "cancel": ck.stop})
    except Exception:
        pass
    mc = getattr(lp, "macro", None)
    try:
        if mc is not None and mc.is_playing():
            out.append({"key": "macro", "kind": "Macro", "desc": getattr(mc, "last_name", "") or "macro",
                        "status": ST_PEND, "when": "agora", "cancel": mc.player.stop})
        if mc is not None and mc.is_recording():
            out.append({"key": "macro_rec", "kind": "Macro", "desc": "gravando", "status": ST_PEND, "when": "agora",
                        "cancel": None})
    except Exception:
        pass
    for rid, ap in list((getattr(lp, "approvals", {}) or {}).items()):
        req = ap.get("req")
        left = req.remaining() if req is not None else 0
        out.append({"key": "ap:" + rid, "kind": "Aprovacao", "desc": ap.get("desc", ""), "status": ST_PEND,
                    "when": ("celular %ds" % left) if req is not None else "no PC", "cancel": ap.get("deny")})
    for i, d in enumerate(list(_done_log(lp))):
        out.append({"key": "d:%d:%s" % (i, d["ts"]), "kind": d["kind"], "desc": d["desc"], "status": ST_DONE,
                    "when": time.strftime("%H:%M", time.localtime(d["ts"])), "cancel": None})
    return out


class QueueWindow:
    def __init__(self, lp):
        from lp_ui import BG, CARD, GOLD, FG, MUTED, INK, FONT, FONT_B, _btn
        self.lp = lp
        tl = self.tl = tk.Toplevel(lp.r)
        tl.title("Fila de tarefas")
        tl.configure(bg=BG)
        sw, sh = tl.winfo_screenwidth(), tl.winfo_screenheight()
        tl.geometry("520x360+%d+%d" % (max(0, sw - 520 - 460), max(10, sh - 360 - 120)))
        tl.minsize(380, 220)
        st = ttk.Style(tl)
        try:
            st.theme_use("clam")
        except Exception:
            pass
        st.configure("Q.Treeview", background=CARD, fieldbackground=CARD, foreground=FG, rowheight=22, font=FONT)
        st.configure("Q.Treeview.Heading", background=BG, foreground=GOLD, font=FONT_B)
        tk.Label(tl, text="FILA DE TAREFAS", bg=BG, fg=GOLD, font=("Segoe UI Semibold", 11)).pack(anchor="w", padx=10, pady=(8, 2))
        cols = ("tipo", "desc", "status", "quando")
        tv = self.tv = ttk.Treeview(tl, columns=cols, show="headings", style="Q.Treeview", selectmode="browse")
        for c, t, w in (("tipo", "Tipo", 90), ("desc", "Descricao", 220), ("status", "Status", 80), ("quando", "Quando", 90)):
            tv.heading(c, text=t)
            tv.column(c, width=w, anchor="w")
        tv.tag_configure(ST_SCHED, foreground="#93c5fd")
        tv.tag_configure(ST_PEND, foreground="#facc15")
        tv.tag_configure(ST_DONE, foreground=MUTED)
        tv.pack(fill="both", expand=True, padx=10, pady=4)
        row = tk.Frame(tl, bg=BG)
        row.pack(fill="x", padx=10, pady=(0, 8))
        self.msg = tk.Label(row, text="", bg=BG, fg=MUTED, font=FONT)
        _btn(row, "Cancelar selecionado", self.cancel_sel).pack(side="left")
        _btn(row, "Limpar feitos", self.clear_done).pack(side="left", padx=6)
        self.msg.pack(side="left", padx=6)
        _btn(row, "Fechar", tl.destroy, fg=MUTED).pack(side="right")
        self._cancel = {}
        self.refresh()

    def alive(self):
        try:
            return bool(self.tl.winfo_exists())
        except Exception:
            return False

    def show(self):
        self.tl.deiconify()
        self.tl.lift()
        self.tl.focus_force()

    def refresh(self):
        if not self.alive():
            return
        sel = self.tv.selection()
        keep = sel[0] if sel else None
        its = items(self.lp)
        self._cancel = {it["key"]: it["cancel"] for it in its}
        self.tv.delete(*self.tv.get_children())
        for it in its:
            self.tv.insert("", "end", iid=it["key"], tags=(it["status"],),
                           values=(it["kind"], it["desc"], it["status"], it["when"]))
        if keep and self.tv.exists(keep):
            self.tv.selection_set(keep)
        if not its:
            self.msg.config(text="Nada na fila")
        self.tl.after(1000, self.refresh)

    def cancel_sel(self):
        sel = self.tv.selection()
        if not sel:
            return self.msg.config(text="Selecione um item")
        fn = self._cancel.get(sel[0])
        if not fn:
            return self.msg.config(text="Esse item nao pode ser cancelado")
        try:
            fn()
            self.msg.config(text="Cancelado")
            log_done(self.lp, "Cancelado", self.tv.item(sel[0], "values")[1])
        except Exception as e:
            self.msg.config(text="Falhou: %s" % type(e).__name__)

    def clear_done(self):
        _done_log(self.lp).clear()


def open_queue(lp):
    w = getattr(lp, "_queue_win", None)
    if w is None or not w.alive():
        w = lp._queue_win = QueueWindow(lp)
    else:
        w.show()
    return w
