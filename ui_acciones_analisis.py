import json
import os
import re
import shutil
import subprocess
import threading
import time
import tkinter as tk
from tkinter import messagebox, ttk
from config_db import (
    censurar_ruta,
    clasificar_severidad,
    debe_ocultar_detalle,
    fmt_hms,
    formatear_duracion_columna,
    formatear_estado_visual,
    formatear_tamano,
)
from motor_ffmpeg import (
    analizar_mejor_pista_donante,
    analizar_pistas_duplicadas_vocal,
    analizar_video_individual,
    obtener_duracion_real_frames,
    obtener_duracion_stream,
    preparar_datos_ondas,
    subprocess_flags,
)
from ui_overlay import mostrar_overlay, ocultar_overlay, actualizar_overlay
from ventanas_ui import abrir_ventana_ondas


def lanzar_ondas_hilo(app, videos):
    videos = [v for v in (videos or []) if v and os.path.exists(v)]
    if not videos:
        messagebox.showwarning("Archivo no disponible", "El archivo de vídeo seleccionado ya no existe o la unidad está desconectada.\n\nPulsa 'Reanalizar Selec.' para actualizar la lista.")
        return
    mostrar_overlay(app, "Generando grafica de ondas", f"Analizando {len(videos)} archivo(s)...")
    def _run():
        try:
            ignorar = bool(app.var_ignorar_micro.get())
            res_ondas, ancho = preparar_datos_ondas(videos, ignorar, cb_progreso=lambda t: actualizar_overlay(app, t))
            ocultar_overlay(app)
            app.root.after(0, lambda: abrir_ventana_ondas(app, res_ondas, ancho))
        except subprocess.TimeoutExpired:
            ocultar_overlay(app)
            app.root.after(0, lambda: messagebox.showerror("Tiempo de espera agotado", "FFmpeg tardó demasiado generando la gráfica de ondas (TimeoutExpired)."))
        except Exception as ex_o:
            ocultar_overlay(app)
            app.root.after(0, lambda e=str(ex_o): messagebox.showerror("Error generando ondas", f"No se pudo generar la gráfica:\n{e}"))
    threading.Thread(target=_run, daemon=True).start()
# === FIN ACCIÓN ===


def lanzar_reanalisis_hilo(app, items):
    mostrar_overlay(app, "Reanalizando seleccionados", f"Procesando {len(items)} archivo(s)...")
    def _run():
        pct = 10 if app.var_porcentaje.get() in ("Fast", "Turbo") else int(app.var_porcentaje.get())
        seg = int(app.var_segundos.get())
        hw = None if app.var_hwaccel.get() == "none" else app.var_hwaccel.get()
        ign = bool(app.var_ignorar_micro.get())
        rep = 0; no_disp = 0; lista_no_disp = []
        for iid, ruta in items:
            actualizar_overlay(app, f"Analizando {os.path.basename(ruta)}...")
            if not os.path.exists(ruta):
                no_disp += 1
                continue
            tam = os.path.getsize(ruta) if os.path.exists(ruta) else -1
            res = analizar_video_individual(ruta, tam, pct, seg, hw, ign, threading.Event())
            if res:
                _, tam, est, det = res
                app.db.guardar_resultado(ruta, tam, est, det)
                umbral_aud = int(str(app.var_umbral_audio.get()).replace("%", "") or 0)
                if est in ("OK", "IGNORADO") or debe_ocultar_detalle(det, ign, umbral_aud):
                    rep += 1
                    app.root.after(0, lambda i=iid: app.tree.delete(i) if app.tree.exists(i) else None)
                else:
                    app.root.after(0, lambda i=iid, e=est, r=censurar_ruta(ruta), d=det: app.tree.item(i, values=(formatear_estado_visual(e, d), formatear_tamano(tam), formatear_duracion_columna(d), r, d), tags=(clasificar_severidad(e, d),)))
        ocultar_overlay(app)
        extra_nd = f" | {no_disp} no disponible(s) (unidad desconectada, conservados)" if no_disp > 0 else ""
        app.actualizar_estado_ui(f"Reanalisis completado: {rep}/{len(items)} reparados{extra_nd}.")
        if no_disp > 0:
            ejemplos = "\n".join(f"  • {x}" for x in lista_no_disp[:8])
            app.root.after(0, lambda n=no_disp, ej=ejemplos: messagebox.showwarning(
                "Archivo(s) no disponible(s)",
                f"No se pudieron reanalizar {n} archivo(s) porque ya no existen o la unidad está desconectada:\n\n{ej}\n\n(Se ha conservado su registro en la lista)." 
            ))
    threading.Thread(target=_run, daemon=True).start()
# === FIN ACCIÓN ===
