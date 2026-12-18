import re
import os
import tkinter as tk
from tkinter import ttk
from config_db import censurar_ruta, clasificar_severidad, debe_ocultar_detalle, fmt_hms, formatear_duracion_columna, formatear_estado_visual, formatear_tamano

def mostrar_overlay(app, titulo, subtitulo="Por favor espera..."):
    def _show():
        if hasattr(app, "overlay_frame") and app.overlay_frame.winfo_exists():
            app.lbl_ov_titulo.config(text=titulo)
            app.lbl_ov_sub.config(text=subtitulo)
            return
        app.overlay_frame = tk.Frame(app.root, bg="#2b2b2b", bd=2, relief=tk.RAISED, padx=24, pady=18)
        app.overlay_frame.place(relx=0.5, rely=0.5, anchor="center")
        app.lbl_ov_titulo = tk.Label(app.overlay_frame, text=titulo, bg="#2b2b2b", fg="#ffffff", font=("Segoe UI", 10, "bold"))
        app.lbl_ov_titulo.pack(pady=(0, 4))
        app.lbl_ov_sub = tk.Label(app.overlay_frame, text=subtitulo, bg="#2b2b2b", fg="#cccccc", font=("Segoe UI", 9))
        app.lbl_ov_sub.pack(pady=(0, 10))
        app.pb_overlay = ttk.Progressbar(app.overlay_frame, mode="indeterminate", length=340)
        app.pb_overlay.pack()
        app.pb_overlay.start(12)
        app.overlay_frame.lift()
    try: app.root.after(0, _show)
    except RuntimeError: pass

def actualizar_overlay(app, subtitulo, porcentaje=None):
    def _upd():
        if hasattr(app, "overlay_frame") and app.overlay_frame.winfo_exists():
            app.lbl_ov_sub.config(text=subtitulo)
            if porcentaje is not None:
                if str(app.pb_overlay.cget("mode")) != "determinate":
                    app.pb_overlay.stop()
                    app.pb_overlay.config(mode="determinate", maximum=100)
                app.pb_overlay["value"] = max(0, min(100, porcentaje))
    try: app.root.after(0, _upd)
    except RuntimeError: pass

def ocultar_overlay(app):
    def _hide():
        if hasattr(app, "overlay_frame") and app.overlay_frame.winfo_exists():
            app.pb_overlay.stop()
            app.overlay_frame.destroy()
    try: app.root.after(0, _hide)
    except RuntimeError: pass

def _coincide_tipo_dano(tipo_sel, estado, detalle):
    if not tipo_sel or tipo_sel == "Todos":
        return True
    det_l = (detalle or "").lower()
    est_l = (estado or "").upper()
    if tipo_sel == "Audio incompleto":
        return "incompleto" in det_l or "sin pista de audio" in det_l
    if tipo_sel == "Post-audio / Créditos":
        return "post-audio" in det_l or "créditos" in det_l or "negro" in det_l
    if tipo_sel == "Error EBML / Cabecera":
        return "ebml" in det_l or "master element" in det_l or "cabecera" in det_l or "chapter track" in det_l
    if tipo_sel == "Error de audio / códec":
        return any(k in det_l for k in ("[aac", "[ac3", "[eac3", "[mp3", "audio", "sample rate", "channel mode", "decode error")) and "incompleto" not in det_l
    if tipo_sel == "Error de vídeo / frames":
        return any(k in det_l for k in ("[h264", "[hevc", "[mpeg4", "[msmpeg4", "nal unit", "time_scale", "intra4x4", "error at mb", "truncating packet", "sin pista de vídeo"))
    if tipo_sel == "Timeout / Lectura":
        return "timeout" in est_l or "lectura" in est_l or "timeout" in det_l
    return True

def recargar_tabla(app):
    for item in app.tree.get_children():
        app.tree.delete(item)
    app.rutas_reales_tree.clear()
    ignorar = app.var_ignorar_micro.get()
    umbral_aud = int(str(app.var_umbral_audio.get()).replace("%", "") or 0)
    q_txt = (app.var_busqueda_txt.get().strip().lower() if getattr(app, "var_busqueda_txt", None) else "")
    tipo_sel = (app.var_filtro_dano.get() if getattr(app, "var_filtro_dano", None) else "Todos")

    analizados = app.db.obtener_analizados()
    carpetas_ign = [os.path.normcase(os.path.normpath(d)) for d in app.config.get("carpetas_ignoradas", list())]

    tot_visibles = 0
    tot_filtrados = 0
    for ruta, datos_reg in analizados.items():
        tam_b, estado, detalle = datos_reg[0], datos_reg[1], datos_reg[2]
        ruta_nc = os.path.normcase(os.path.normpath(ruta))
        if any(ruta_nc == d or ruta_nc.startswith(d + os.sep) for d in carpetas_ign):
            continue
        if estado not in ("OK", "IGNORADO"):
            if debe_ocultar_detalle(detalle, ignorar, umbral_aud):
                continue
            tot_visibles += 1
            if not _coincide_tipo_dano(tipo_sel, estado, detalle):
                continue
            if q_txt and (q_txt not in ruta.lower() and q_txt not in (detalle or "").lower()):
                continue
            tot_filtrados += 1
            det_hms = re.sub(r"\b(\d{2,3}):(\d{2})\b", lambda m: fmt_hms(int(m.group(1))*60 + int(m.group(2))) if int(m.group(1)) >= 60 else m.group(0), detalle)
            tag_sev = clasificar_severidad(estado, detalle)
            iid = app.tree.insert("", tk.END, values=(formatear_estado_visual(estado, detalle), formatear_tamano(tam_b), formatear_duracion_columna(detalle), censurar_ruta(ruta), det_hms), tags=(tag_sev,))
            app.rutas_reales_tree[iid] = ruta

    if getattr(app, "var_conteo_busq", None):
        if q_txt or tipo_sel != "Todos":
            app.var_conteo_busq.set(f"Mostrando {tot_filtrados} de {tot_visibles}")
        else:
            app.var_conteo_busq.set(f"Total: {tot_visibles}")

class ToolTip:
    def __init__(self, widget, texto):
        self.widget = widget
        self.texto = texto
        self.tip_win = None
        widget.bind("<Enter>", self.mostrar)
        widget.bind("<Leave>", self.ocultar)

    def mostrar(self, event=None):
        if self.tip_win or not self.texto:
            return
        x = self.widget.winfo_rootx() + 20
        y = self.widget.winfo_rooty() + self.widget.winfo_height() + 6
        self.tip_win = tw = tk.Toplevel(self.widget)
        tw.wm_overrideredirect(True)
        tw.wm_geometry(f"+{x}+{y}")
        lbl = tk.Label(tw, text=self.texto, justify=tk.LEFT, background="#ffffe0", foreground="#111111", relief=tk.SOLID, borderwidth=1, padx=8, pady=6, font=("Segoe UI", 8))
        lbl.pack()

    def ocultar(self, event=None):
        if self.tip_win:
            self.tip_win.destroy()
            self.tip_win = None