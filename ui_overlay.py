import os
import tkinter as tk
from tkinter import ttk
from config_db import MICRO_ERRORES_AUDIO, censurar_ruta, formatear_tamano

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

def actualizar_overlay(app, subtitulo):
    def _upd():
        if hasattr(app, "overlay_frame") and app.overlay_frame.winfo_exists():
            app.lbl_ov_sub.config(text=subtitulo)
    try: app.root.after(0, _upd)
    except RuntimeError: pass

def ocultar_overlay(app):
    def _hide():
        if hasattr(app, "overlay_frame") and app.overlay_frame.winfo_exists():
            app.pb_overlay.stop()
            app.overlay_frame.destroy()
    try: app.root.after(0, _hide)
    except RuntimeError: pass

def recargar_tabla(app):
    for item in app.tree.get_children():
        app.tree.delete(item)
    app.rutas_reales_tree.clear()
    analizados = app.db.obtener_analizados()
    ignorar = app.var_ignorar_micro.get()
    errores = 0
    for ruta, datos_reg in analizados.items():
        tam_b, estado, detalle = datos_reg[0], datos_reg[1], datos_reg[2]
        if estado not in ("OK", "IGNORADO"):
            if ignorar and any(m in detalle for m in MICRO_ERRORES_AUDIO):
                continue
            iid = app.tree.insert("", tk.END, values=(estado, formatear_tamano(tam_b), censurar_ruta(ruta), detalle))
            app.rutas_reales_tree[iid] = ruta
            errores += 1
    if analizados:
        app.var_estado.set(f"Sesion restaurada: {len(analizados)} verificados ({errores} con errores).")
