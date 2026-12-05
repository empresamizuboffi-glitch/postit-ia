# -*- coding: utf-8 -*-
"""Post-it IA - tela de Configuracoes: atalhos (gravar combinacao + conflitos), ferramentas das APIs (chave, atalho,
liga/desliga, testar), timers/alarmes, macros e auto clicker (lp_macro), Deezer e geral (exportar/importar)."""
import ctypes
import json
import os
import time

import tkinter as tk
from tkinter import ttk, filedialog, messagebox

import lp_core as C
from lp_ui import (BG, BG2, CARD, CARD_HOVER, BORDER, GOLD, FG, MUTED, RED, GREEN, YELLOW, INK, FONT, FONT_B, MONO,
                   THEME, OVERRIDE_ENV, _btn, _scroll_frame)


def _mods_now():
    gk = ctypes.windll.user32.GetAsyncKeyState
    m = 0
    if gk(0x11) & 0x8000:
        m |= C.MOD_CTRL
    if gk(0x12) & 0x8000:
        m |= C.MOD_ALT
    if gk(0x10) & 0x8000:
        m |= C.MOD_SHIFT
    if gk(0x5B) & 0x8000 or gk(0x5C) & 0x8000:
        m |= C.MOD_WIN
    return m


def build(lp, tab=None):
    tl = tk.Toplevel(lp.r)
    tl.title("Post-it IA - Configuracoes e atalhos")
    tl.configure(bg=BG)
    sw, sh = tl.winfo_screenwidth(), tl.winfo_screenheight()
    tl.geometry("640x620+%d+%d" % (max(0, (sw - 640) // 2), max(10, (sh - 620) // 2 - 20)))
    tl.minsize(520, 420)
    st = ttk.Style(tl)
    try:
        st.theme_use("clam")
    except Exception:
        pass
    st.configure("TNotebook", background=BG, borderwidth=0)
    st.configure("TNotebook.Tab", background=CARD, foreground=MUTED, padding=(9, 4), font=FONT_B)
    st.map("TNotebook.Tab", background=[("selected", GOLD)], foreground=[("selected", INK)])
    st.configure("TCombobox", fieldbackground=CARD, background=CARD, foreground=FG)
    nb = ttk.Notebook(tl)
    nb.pack(fill="both", expand=True, padx=6, pady=6)
    status = tk.Label(tl, text="", bg=BG, fg=MUTED, font=FONT, anchor="w")
    status.pack(fill="x", padx=10, pady=(0, 6))
    S = Settings(lp, tl, nb, status)
    tabs = {}
    for key, title, fn in (("atalhos", "Atalhos", S.tab_hotkeys), ("apis", "APIs (gratis)", S.tab_apis),
                           ("timers", "Timers e alarmes", S.tab_timers), ("macros", "Macros e clicker", S.tab_macros),
                           ("deezer", "Deezer", S.tab_deezer), ("celular", "Celular", S.tab_phone),
                           ("geral", "Geral", S.tab_general)):
        f = tk.Frame(nb, bg=BG)
        nb.add(f, text=title)
        tabs[key] = f
        try:
            fn(f)
        except Exception as e:
            tk.Label(f, text="Falhou: %s" % lp._clean(e), bg=BG, fg=RED).pack(padx=10, pady=10)
    if tab in tabs:
        nb.select(tabs[tab])
    # macros podem ter ganhado atalho na aba deles: reaplica ao trocar de aba e ao fechar
    nb.bind("<<NotebookTabChanged>>", lambda e: S.reapply(quiet=True))

    def on_close():
        S.reapply(quiet=True)
        tl.destroy()
    tl.protocol("WM_DELETE_WINDOW", on_close)
    S.show_conflicts()
    return tl


class Settings:
    def __init__(self, lp, tl, nb, status):
        self.lp, self.tl, self.nb, self.status = lp, tl, nb, status
        self.buttons = {}     # action id -> Label do atalho
        self.recording = None

    # ------------------------------------------------------ atalhos
    def msg(self, text, color=MUTED):
        self.status.config(text=text, fg=color)

    def reapply(self, quiet=False):
        failed = self.lp.apply_hotkeys()
        self.show_conflicts(failed, quiet)

    def show_conflicts(self, failed=None, quiet=False):
        m = self.lp.mapping()
        conf = C.find_conflicts(m)
        failed = self.lp.hk_failed if failed is None else failed
        for aid, b in self.buttons.items():
            if not b.winfo_exists():
                continue
            why = conf.get(aid) or failed.get(aid)
            b.config(fg=RED if why else GOLD)
        bad = {k: v for k, v in list(conf.items()) + list(failed.items())}
        if bad:
            self.msg("Atencao: " + "; ".join("%s: %s" % (C.ACTION_LABEL.get(k) or (self.lp.T.TOOL.get(k) or [k, k, k])[2], v)
                                             for k, v in list(bad.items())[:3]), RED)
        elif not quiet:
            self.msg("Atalhos ativos: %d, sem conflitos" % len(self.lp.hotkeys.active), GREEN)

    def _hk_row(self, parent, aid, label, extra=None):
        row = tk.Frame(parent, bg=BG)
        row.pack(fill="x", padx=6, pady=1)
        if extra:
            extra(row)
        tk.Label(row, text=label, bg=BG, fg=FG, font=FONT, anchor="w").pack(side="left", fill="x", expand=True)
        cur = self.lp.cfg["hotkeys"].get(aid, "") or "\u2014"
        b = tk.Label(row, text=cur, bg=CARD, fg=GOLD, font=MONO, width=22, cursor="hand2", pady=2,
                     highlightthickness=1, highlightbackground=BORDER)
        b.pack(side="left", padx=4)
        b.bind("<Button-1>", lambda e: self.record(aid, b))
        x = tk.Label(row, text="\u00d7", bg=BG, fg=MUTED, cursor="hand2", font=FONT_B)
        x.pack(side="left")
        x.bind("<Button-1>", lambda e: self.set_combo(aid, "", b))
        self.buttons[aid] = b
        return row

    def record(self, aid, b):
        if self.recording:
            return
        self.recording = aid
        self.lp.hotkeys.stop()          # solta os globais para a combinacao chegar aqui
        b.config(text="pressione a combinacao...", fg=YELLOW)
        self.msg("Pressione a nova combinacao (Esc cancela, Backspace limpa)", YELLOW)
        self.tl.focus_force()

        def on_key(e):
            vk = e.keycode
            if vk in C.MOD_VKS:
                return "break"
            mods = _mods_now()
            self.tl.unbind("<KeyPress>")
            self.recording = None
            if vk == 0x1B and not mods:
                b.config(text=self.lp.cfg["hotkeys"].get(aid, "") or "\u2014", fg=GOLD)
                self.reapply(quiet=True)
                self.msg("Cancelado")
                return "break"
            if vk == 0x08 and not mods:
                self.set_combo(aid, "", b)
                return "break"
            self.set_combo(aid, C.format_combo(mods, vk), b)
            return "break"
        self.tl.bind("<KeyPress>", on_key)

    def set_combo(self, aid, combo, b):
        if aid.startswith("timer:"):
            for t in self.lp.cfg.get("timers") or []:
                if "timer:" + t["id"] == aid:
                    t["hotkey"] = combo
        else:
            self.lp.cfg["hotkeys"][aid] = combo
        if aid == "macro_rec" and self.lp.macro:
            self.lp.macro.stop_combo = combo or "Ctrl+Alt+F9"
        self.lp.save()
        b.config(text=combo or "\u2014")
        self.reapply()
        if combo:
            conf = C.find_conflicts(self.lp.mapping()).get(aid) or self.lp.hk_failed.get(aid)
            self.msg(("%s -> %s" % (aid, combo)) + (" | CONFLITO: " + conf if conf else " | ok"), RED if conf else GREEN)

    def tab_hotkeys(self, f):
        top = tk.Frame(f, bg=BG)
        top.pack(fill="x", padx=6, pady=4)
        tk.Label(top, text="Clique no atalho e aperte a nova combinacao. Vermelho = conflito.", bg=BG, fg=MUTED,
                 font=FONT).pack(side="left")
        _btn(top, "Restaurar padroes", self.reset_hotkeys, fg=MUTED).pack(side="right")
        outer, inner = _scroll_frame(f)
        outer.pack(fill="both", expand=True)
        for aid, label, _d in C.ACTIONS:
            self._hk_row(inner, aid, label)
        tk.Label(inner, text="(Atalhos das APIs ficam na aba APIs; dos timers, na aba Timers; das macros, na aba Macros.)",
                 bg=BG, fg=MUTED, font=("Segoe UI", 8)).pack(pady=6)

    def reset_hotkeys(self):
        if not messagebox.askyesno("Restaurar", "Voltar todos os atalhos para o padrao?", parent=self.tl):
            return
        self.lp.cfg["hotkeys"] = {a: k for a, _l, k in C.ACTIONS}
        for t in self.lp.T.TOOLS:
            self.lp.cfg["hotkeys"][t[0]] = t[3]
        self.lp.save()
        for aid, b in self.buttons.items():
            if b.winfo_exists() and aid in self.lp.cfg["hotkeys"]:
                b.config(text=self.lp.cfg["hotkeys"][aid] or "\u2014")
        self.reapply()

    # ------------------------------------------------------ APIs
    def tab_apis(self, f):
        T = self.lp.T
        import ai_router as R
        tk.Label(f, text="Cada API: chave (nunca aparece), funcoes com atalho proprio, liga/desliga e Testar.",
                 bg=BG, fg=MUTED, font=FONT).pack(anchor="w", padx=8, pady=4)
        outer, inner = _scroll_frame(f)
        outer.pack(fill="both", expand=True)
        env = R.env()
        apis = []
        for t in T.TOOLS:
            if t[1] not in apis:
                apis.append(t[1])
        off = set(self.lp.cfg.get("tools_off") or [])
        for api in apis:
            hdr = tk.Frame(inner, bg=CARD)
            hdr.pack(fill="x", padx=4, pady=(8, 2))
            var = T.API_VARS.get(api, "")
            has = True if api == "Shodan" else bool(R.gemini_keys()) if api == "Gemini" else bool(str(env.get(var) or "").strip())
            tk.Label(hdr, text=api, bg=CARD, fg=GOLD, font=("Segoe UI Semibold", 10)).pack(side="left", padx=8, pady=3)
            kl = tk.Label(hdr, text=("\u25CF sem chave (gratis)" if api == "Shodan" else "\u25CF chave ok" if has else "\u25CB sem chave"), bg=CARD, fg=GREEN if has else RED, font=FONT)
            kl.pack(side="left", padx=6)
            if api == "Shodan" and False:
                pl = tk.Label(hdr, text="plano: ...", bg=CARD, fg=MUTED, font=("Segoe UI", 8))
                pl.pack(side="left", padx=4)
                import lp_ai
                self.lp.bg(lp_ai.shodan_plan, lambda p, pl=pl: pl.winfo_exists() and pl.config(
                    text=("plano %s" % p["plan"]) + ("" if p["member"] else " - sem membership: host/busca caem no InternetDB gratis"),
                    fg=GREEN if p["member"] else YELLOW) if p else pl.config(text="plano ?"))
            _btn(hdr, "Chave...", lambda a=api, v=var, k=kl: self.key_dialog(a, v, k), bg=CARD, fg=MUTED).pack(side="right", padx=4, pady=2)
            for tid, _api, label, _hk, kind in [t for t in T.TOOLS if t[1] == api]:
                v = tk.BooleanVar(value=tid not in off)

                def mk(row, tid=tid, v=v):
                    cb = tk.Checkbutton(row, variable=v, bg=BG, activebackground=BG, selectcolor=CARD, fg=FG,
                                        command=lambda: self.toggle_tool(tid, v.get()))
                    cb.pack(side="left")
                row = self._hk_row(inner, tid, label, mk)
                _btn(row, "\u25B6", lambda t=tid: self.lp.tool(t), fg=GREEN, padx=4, pady=0).pack(side="left", padx=2)
        if self.lp.cfg.get("or_model"):
            tk.Label(inner, text="Modelo OpenRouter escolhido: " + self.lp.cfg["or_model"], bg=BG, fg=MUTED, font=FONT).pack(pady=6)

    def toggle_tool(self, tid, on):
        off = set(self.lp.cfg.get("tools_off") or [])
        (off.discard if on else off.add)(tid)
        self.lp.cfg["tools_off"] = sorted(off)
        self.lp.save()
        self.reapply()
        self.msg("%s %s" % (tid, "ligada" if on else "desligada"), GREEN if on else MUTED)

    def key_dialog(self, api, var, klabel):
        d = tk.Toplevel(self.tl)
        d.title("Chave - " + api)
        d.configure(bg=BG)
        d.attributes("-topmost", True)
        d.geometry("+%d+%d" % (self.tl.winfo_x() + 80, self.tl.winfo_y() + 120))
        tk.Label(d, text="Nova chave para %s (%s)\nFica so neste PC em .secrets\\postit_ia.env e vence as outras.\n"
                         "O valor nunca e mostrado." % (api, var), bg=BG, fg=MUTED, font=FONT, justify="left").pack(padx=12, pady=8)
        e = tk.Entry(d, show="\u2022", width=44, bg=CARD, fg=FG, insertbackground=FG, relief="flat")
        e.pack(padx=12, pady=4, ipady=4)
        e.focus_set()
        m = tk.Label(d, text="", bg=BG, fg=MUTED, font=FONT)
        m.pack()

        def save():
            k = e.get().strip()
            e.delete(0, "end")
            if len(k) < 8 or "\n" in k:
                m.config(text="Chave invalida", fg=RED)
                return
            try:
                write_override(var, k)
                import ai_router as R
                R.reload()
                klabel.config(text="\u25CF chave ok (nova)", fg=GREEN)
                m.config(text="Salva. Use Testar na funcao.", fg=GREEN)
            except Exception as ex:
                m.config(text="Nao salvei (%s)" % type(ex).__name__, fg=RED)

        def remove():
            try:
                write_override(var, None)
                import ai_router as R
                R.reload()
                m.config(text="Removida a chave daqui (volta a usar a do Post-it)", fg=GREEN)
            except Exception as ex:
                m.config(text="Falhou (%s)" % type(ex).__name__, fg=RED)
        row = tk.Frame(d, bg=BG)
        row.pack(pady=8)
        _btn(row, "Salvar", save).pack(side="left", padx=4)
        _btn(row, "Remover override", remove, fg=MUTED).pack(side="left", padx=4)
        _btn(row, "Fechar", d.destroy, fg=MUTED).pack(side="left", padx=4)

    # ------------------------------------------------------ timers
    def tab_timers(self, f):
        lp = self.lp
        tk.Label(f, text="Timers prontos (cada um com atalho e som). Ativos agora e alarmes por horario abaixo.",
                 bg=BG, fg=MUTED, font=FONT).pack(anchor="w", padx=8, pady=4)
        box = tk.Frame(f, bg=BG)
        box.pack(fill="x")

        def draw():
            for w in box.winfo_children():
                w.destroy()
            for t in lp.cfg.get("timers") or []:
                aid = "timer:" + t["id"]
                row = tk.Frame(box, bg=BG)
                row.pack(fill="x", padx=6, pady=1)
                tk.Label(row, text="%s  (%s, %s x%d)" % (t["name"], lp._fmt(t["seconds"]), t.get("sound"), t.get("repeat", 2)),
                         bg=BG, fg=FG, font=FONT, anchor="w").pack(side="left", fill="x", expand=True)
                b = tk.Label(row, text=t.get("hotkey") or "\u2014", bg=CARD, fg=GOLD, font=MONO, width=20, cursor="hand2",
                             highlightthickness=1, highlightbackground=BORDER)
                b.pack(side="left", padx=4)
                b.bind("<Button-1>", lambda e, a=aid, bb=b: self.record(a, bb))
                self.buttons[aid] = b
                _btn(row, "\u25B6", lambda t=t: lp.add_timer(t["seconds"], t["name"], t.get("sound"), t.get("repeat", 2)),
                     fg=GREEN, padx=4, pady=0).pack(side="left", padx=2)
                _btn(row, "\u00d7", lambda t=t: (lp.cfg["timers"].remove(t), lp.save(), self.reapply(True), draw()),
                     fg=RED, padx=4, pady=0).pack(side="left")
        draw()
        add = tk.Frame(f, bg=CARD)
        add.pack(fill="x", padx=6, pady=6)
        vn, vm, vs, vr = tk.StringVar(value="Meu timer"), tk.StringVar(value="15"), tk.StringVar(value="Alarm02.wav"), tk.StringVar(value="2")
        for lab, w in (("Nome", tk.Entry(add, textvariable=vn, width=14, bg=BG2, fg=FG, insertbackground=FG, relief="flat")),
                       ("Min", tk.Entry(add, textvariable=vm, width=5, bg=BG2, fg=FG, insertbackground=FG, relief="flat")),
                       ("Som", ttk.Combobox(add, textvariable=vs, values=C.sound_list(), width=14)),
                       ("x", tk.Entry(add, textvariable=vr, width=3, bg=BG2, fg=FG, insertbackground=FG, relief="flat"))):
            tk.Label(add, text=lab, bg=CARD, fg=MUTED, font=FONT).pack(side="left", padx=(6, 2))
            w.pack(side="left", pady=4)

        def pick_sound():
            p = filedialog.askopenfilename(parent=self.tl, filetypes=[("WAV", "*.wav")])
            if p:
                vs.set(p)
        _btn(add, "...", pick_sound, padx=4, pady=0).pack(side="left", padx=2)
        _btn(add, "\U0001F50A", lambda: C.play_sound(vs.get(), 1), padx=4, pady=0).pack(side="left", padx=2)

        def add_t():
            try:
                secs = int(float(vm.get().replace(",", ".")) * 60)
                lp.cfg.setdefault("timers", []).append({"id": "u%x" % int(time.time() * 1000), "name": vn.get() or "Timer",
                                                        "seconds": secs, "sound": vs.get(), "repeat": int(vr.get() or 2), "hotkey": ""})
                lp.save()
                draw()
                self.msg("Timer criado - clique no atalho dele para definir a tecla", GREEN)
            except Exception:
                self.msg("Minutos invalidos", RED)
        _btn(add, "+ Adicionar", add_t).pack(side="right", padx=6)
        act = tk.Label(f, text="", bg=BG, fg=FG, font=MONO, justify="left", anchor="w")
        act.pack(fill="x", padx=8, pady=4)

        def upd():
            if not act.winfo_exists():
                return
            now = time.time()
            s = "Ativos: " + (", ".join("%s %s" % (t["label"], lp._fmt(t["end"] - now)) for t in lp.timers) or "nenhum")
            al = lp.cfg.get("alarms") or []
            s += "\nAlarmes: " + (", ".join("%s %s%s" % (a["time"], a.get("label", ""), "" if a.get("on", True) else " (off)") for a in al) or "nenhum")
            act.config(text=s)
            act.after(1000, upd)
        upd()
        row = tk.Frame(f, bg=BG)
        row.pack(fill="x", padx=6)
        _btn(row, "Novo timer/alarme...", lp.timer_dialog).pack(side="left")
        _btn(row, "Cancelar timers", lp.cancel_timers, fg=MUTED).pack(side="left", padx=4)
        _btn(row, "Apagar alarmes", lambda: (lp.cfg.update(alarms=[]), lp.save()), fg=MUTED).pack(side="left")

    # ------------------------------------------------------ macros e clicker
    def tab_macros(self, f):
        lp = self.lp
        top = tk.Frame(f, bg=BG)
        top.pack(fill="x", padx=6, pady=2)
        tk.Label(top, text="Clicker: %s  |  Gravar: %s  |  Ultima: %s  |  EMERGENCIA: %s   (troque na aba Atalhos)" % (
            lp.cfg["hotkeys"].get("clicker"), lp.cfg["hotkeys"].get("macro_rec"), lp.cfg["hotkeys"].get("macro_last"),
            lp.cfg["hotkeys"].get("panic")), bg=BG, fg=MUTED, font=("Segoe UI", 8), wraplength=600, justify="left").pack(side="left")
        tk.Label(f, text="Bloqueado com o LoL em primeiro plano (Vanguard).", bg=BG, fg=YELLOW, font=("Segoe UI", 8)).pack(anchor="w", padx=8)
        if not getattr(lp, "M", None):
            tk.Label(f, text="lp_macro.py nao carregou", bg=BG, fg=RED).pack()
            return
        host = tk.Frame(f, bg=BG)
        host.pack(fill="both", expand=True)
        lp.M.build_macro_tab(host, THEME).pack(fill="both", expand=True)
        row = tk.Frame(f, bg=BG)
        row.pack(fill="x", padx=6, pady=4)
        _btn(row, "Aplicar atalhos das macros", lambda: self.reapply(), fg=GREEN).pack(side="left")
        _btn(row, "PARAR TUDO", lambda: lp.panic(), fg=RED).pack(side="right")

    # ------------------------------------------------------ Deezer
    def tab_deezer(self, f):
        lp = self.lp
        d = lp.cfg.setdefault("deezer", {})
        tk.Label(f, text="Deezer dentro do Post-it: janela WebView2 propria, criada so quando voce abre.\n"
                         "Login fica salvo no perfil deezer-webview. Fechar/ocultar mantem a musica tocando.",
                 bg=BG, fg=MUTED, font=FONT, justify="left").pack(anchor="w", padx=8, pady=6)
        row = tk.Frame(f, bg=BG)
        row.pack(fill="x", padx=6, pady=4)
        for txt, cmd in (("Abrir", "open"), ("Ocultar", "hide"), ("Play/Pause", "play_pause"), ("\u23EE", "prev"),
                         ("\u23ED", "next"), ("Descarregar (libera RAM)", "unload")):
            _btn(row, txt, lambda c=cmd: lp.deezer_cmd(c)).pack(side="left", padx=2)
        ram = tk.Label(f, text="RAM: -", bg=BG, fg=FG, font=MONO)
        ram.pack(anchor="w", padx=8, pady=6)
        _btn(f, "Medir RAM agora", lambda: lp.deezer_cmd("ram", done=lambda t: ram.winfo_exists() and ram.config(text=t))).pack(anchor="w", padx=8)
        r2 = tk.Frame(f, bg=BG)
        r2.pack(fill="x", padx=8, pady=8)
        tk.Label(r2, text="Descarregar sozinho apos (min oculto, 0 = nunca, musica segue):", bg=BG, fg=MUTED, font=FONT).pack(side="left")
        v = tk.StringVar(value=str(d.get("unload_min", 0)))
        e = tk.Entry(r2, textvariable=v, width=5, bg=CARD, fg=FG, insertbackground=FG, relief="flat")
        e.pack(side="left", padx=4)

        def save():
            try:
                d["unload_min"] = max(0, int(float(v.get())))
                lp.save()
                if lp.deezer is not None:
                    lp.deezer.unload_min = d["unload_min"]
                self.msg("Deezer: descarregar apos %s min" % d["unload_min"], GREEN)
            except Exception:
                self.msg("Valor invalido", RED)
        _btn(r2, "Salvar", save).pack(side="left")
        tk.Label(f, text="Atalhos: %s mostrar/ocultar | %s play/pause | %s / %s proxima/anterior | teclas de midia do teclado" % (
            lp.cfg["hotkeys"].get("deezer"), lp.cfg["hotkeys"].get("deezer_play"), lp.cfg["hotkeys"].get("deezer_next"),
            lp.cfg["hotkeys"].get("deezer_prev")), bg=BG, fg=MUTED, font=("Segoe UI", 8), wraplength=600, justify="left").pack(anchor="w", padx=8, pady=6)

    # ------------------------------------------------------ celular (aprovacao via ntfy)
    def tab_phone(self, f):
        import lp_approve as A
        lp = self.lp
        p = A.phone_cfg(lp.cfg)
        tk.Label(f, text="Aprovar acoes arriscadas pelo celular", bg=BG, fg=GOLD, font=FONT_B).pack(anchor="w", padx=10, pady=(10, 2))
        tk.Label(f, text="Apagar, esvaziar Lixeira, desligar/reiniciar, instalar, forcar fechar processo e fechar o LoL "
                         "em partida mandam uma notificacao com Permitir / Negar. A confirmacao aqui no PC continua: "
                         "o primeiro que responder vence. Sem resposta em 90 s = negado. Usa ntfy.sh (gratis, sem conta).",
                 bg=BG, fg=MUTED, font=FONT, wraplength=600, justify="left").pack(anchor="w", padx=10)
        var = tk.BooleanVar(value=bool(p.get("enabled") and p.get("topic")))
        row = tk.Frame(f, bg=BG)
        row.pack(fill="x", padx=10, pady=8)
        topic_var = tk.StringVar(value=p.get("topic") or "(nenhum - clique em Criar meu topico)")
        qr = tk.Canvas(f, width=180, height=180, bg="white", highlightthickness=0)

        def draw_qr():
            qr.delete("all")
            if not p.get("topic"):
                qr.create_text(90, 90, text="sem topico", fill="#555")
                return
            m = A.qr_matrix(A.subscribe_url(lp.cfg))
            if not m:
                qr.create_text(90, 90, text="QR indisponivel", fill="#555")
                return
            n = len(m)
            s = max(1, 180 // n)
            off = (180 - s * n) // 2
            for y, line in enumerate(m):
                for x, on in enumerate(line):
                    if on:
                        qr.create_rectangle(off + x * s, off + y * s, off + x * s + s, off + y * s + s, fill="black", width=0)

        def toggle():
            if var.get() and not p.get("topic"):
                var.set(False)
                return self.msg("Crie o topico primeiro", RED)
            p["enabled"] = bool(var.get())
            lp.save()
            self.msg("Aprovacao pelo celular %s" % ("ligada" if p["enabled"] else "desligada"), GREEN)

        def create():
            if p.get("topic") and not messagebox.askyesno("Novo topico", "Trocar o topico? Voce vai precisar assinar de novo no celular.", parent=self.tl):
                return
            p["topic"] = A.new_topic()
            p["enabled"] = True
            var.set(True)
            lp.save()
            topic_var.set(p["topic"])
            draw_qr()
            self.msg("Topico criado e aprovacao ligada. Assine no app ntfy e clique em Testar.", GREEN)

        def copy():
            if p.get("topic"):
                lp.set_clip(p["topic"])
                self.msg("Topico copiado", GREEN)

        def test():
            if not p.get("topic"):
                return self.msg("Crie o topico primeiro", RED)
            self.msg("Enviei um teste para o celular. Toque em Permitir ou Negar (90 s)...", MUTED)
            req = A.Request(lp.cfg, "Teste do Post-it: toque em Permitir ou Negar.")
            lp.approvals[req.id] = {"desc": "teste de aprovacao", "req": req, "deny": req.cancel}

            def done(res):
                lp.approvals.pop(req.id, None)
                txt = {"allow": ("Funcionou: voce tocou PERMITIR", GREEN), "deny": ("Funcionou: voce tocou NEGAR", GREEN),
                       "timeout": ("Sem resposta em 90 s (confira se assinou o topico)", RED),
                       "cancel": ("Teste cancelado", MUTED)}.get(res, ("Falhou: %s" % res, RED))
                lp.ui(lambda: self.tl.winfo_exists() and self.msg(*txt))
                try:
                    import lp_queue
                    lp_queue.log_done(lp, "Aprovacao", "teste: %s" % res)
                except Exception:
                    pass
            req.start(done)

        tk.Checkbutton(row, text="Ligado", variable=var, command=toggle, bg=BG, fg=FG, selectcolor=CARD,
                       activebackground=BG, activeforeground=FG, font=FONT).pack(side="left")
        _btn(row, "Criar meu topico", create).pack(side="left", padx=6)
        _btn(row, "Testar aprovacao", test).pack(side="left", padx=6)
        r2 = tk.Frame(f, bg=BG)
        r2.pack(fill="x", padx=10)
        tk.Label(r2, text="Topico:", bg=BG, fg=MUTED, font=FONT).pack(side="left")
        tk.Entry(r2, textvariable=topic_var, state="readonly", readonlybackground=CARD, fg=FG, relief="flat",
                 font=("Consolas", 9), width=48).pack(side="left", padx=4)
        _btn(r2, "Copiar", copy).pack(side="left")
        qr.pack(anchor="w", padx=10, pady=8)
        draw_qr()
        tk.Label(f, text="No iPhone: instale 'ntfy' na App Store > + > cole o topico (servidor ntfy.sh) > Inscrever. "
                         "Permita notificacoes. O QR abre o topico no navegador do celular.",
                 bg=BG, fg=MUTED, font=FONT, wraplength=600, justify="left").pack(anchor="w", padx=10)

    # ------------------------------------------------------ geral
    def tab_general(self, f):
        lp = self.lp
        v1 = tk.BooleanVar(value=bool(lp.cfg.get("start_in_tray", True)))
        v2 = tk.BooleanVar(value=bool(lp.cfg.get("mini")))
        for txt, var, key in (("Iniciar escondido na bandeja (icone perto do relogio)", v1, "start_in_tray"),
                              ("Modo mini quando recolhido (pilula pequena 92x40)", v2, "mini")):
            tk.Checkbutton(f, text=txt, variable=var, bg=BG, fg=FG, selectcolor=CARD, activebackground=BG, activeforeground=FG,
                           font=FONT, command=lambda k=key, vv=var: self._set_flag(k, vv.get())).pack(anchor="w", padx=10, pady=4)
        tk.Label(f, text="Modo Game ligado: o Post-it nunca some (fica visivel mesmo se estava na bandeja).",
                 bg=BG, fg=MUTED, font=FONT).pack(anchor="w", padx=10)
        row = tk.Frame(f, bg=BG)
        row.pack(fill="x", padx=10, pady=14)
        _btn(row, "Exportar config (atalhos, timers, macros)", self.export).pack(side="left")
        _btn(row, "Importar...", self.import_).pack(side="left", padx=6)
        tk.Label(f, text="Chat: Automatico = Gemini (gemini-3.5-flash-lite) -> Groq -> OpenRouter :free. Troque no seletor do chat.\n"
                         "Historico: postit_chat_history.json | Notas rapidas: postit_notas_rapidas.md | Log: postit_ia.log",
                 bg=BG, fg=MUTED, font=FONT, justify="left").pack(anchor="w", padx=10, pady=6)

    def _set_flag(self, key, val):
        self.lp.cfg[key] = bool(val)
        self.lp.save()
        if key == "mini" and self.lp.app.collapsed:
            self.lp.apply_mini()
        self.msg("Salvo", GREEN)

    def export(self):
        p = filedialog.asksaveasfilename(parent=self.tl, defaultextension=".json", initialfile="postit-postit-config.json",
                                         filetypes=[("JSON", "*.json")])
        if not p:
            return
        data = {"postit_ia": self.lp.cfg, "macros": self.lp.macro.store.list() if self.lp.macro else [],
                "exported": time.strftime("%Y-%m-%d %H:%M")}
        with open(p, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=1)
        self.msg("Exportado: " + p, GREEN)

    def import_(self):
        p = filedialog.askopenfilename(parent=self.tl, filetypes=[("JSON", "*.json")])
        if not p:
            return
        try:
            with open(p, encoding="utf-8") as fh:
                data = json.load(fh)
            cfg = data.get("postit_ia") if isinstance(data, dict) else None
            if not isinstance(cfg, dict):
                raise ValueError("arquivo sem 'postit_ia'")
            self.lp.cfg = C._merge(self.lp.cfg, cfg)
            self.lp.save()
            n = 0
            if self.lp.macro:
                for mc in data.get("macros") or []:
                    try:
                        self.lp.macro.store.save(mc)
                        n += 1
                    except Exception:
                        pass
            self.reapply()
            self.msg("Importado (%d macros). Reabra esta janela para ver tudo." % n, GREEN)
        except Exception as e:
            self.msg("Importacao falhou: %s" % self.lp._clean(e), RED)


def write_override(var, value):
    """Grava/remove VAR no .secrets\\postit_ia.env (lido primeiro pelo ai_router neste processo)."""
    os.makedirs(os.path.dirname(OVERRIDE_ENV), exist_ok=True)
    lines = []
    try:
        with open(OVERRIDE_ENV, encoding="utf-8") as fh:
            lines = [ln for ln in fh.read().splitlines() if not ln.startswith(var + "=")]
    except OSError:
        pass
    if value:
        lines.append("%s=%s" % (var, value))
    tmp = OVERRIDE_ENV + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:       # escrita atomica: queda de energia nao zera as chaves
        fh.write("\n".join(lines) + ("\n" if lines else ""))
    os.replace(tmp, OVERRIDE_ENV)
