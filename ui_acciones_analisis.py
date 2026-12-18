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
    if not items:
        return

    # Comprobar antes de lanzar el hilo qué archivos existen y cuáles ya no están en disco
    existentes = []
    inexistentes = []
    for iid, ruta in items:
        if ruta and os.path.exists(ruta):
            existentes.append((iid, ruta))
        else:
            inexistentes.append((iid, ruta))

    if inexistentes:
        ejemplos = "\n".join(f"  • {os.path.basename(r)}" for _, r in inexistentes[:10])
        if len(inexistentes) > 10:
            ejemplos += f"\n  ... y {len(inexistentes) - 10} más."
        if messagebox.askyesno(
            "Archivos no encontrados",
            f"Los siguientes {len(inexistentes)} archivo(s) seleccionado(s) ya no existen en el disco (o su unidad está desconectada):\n\n"
            f"{ejemplos}\n\n"
            "¿Deseas quitarlos de la lista y de la base de datos?"
        ):
            for iid, ruta in inexistentes:
                app.db.eliminar_registro(ruta)
                if app.tree.exists(iid):
                    app.tree.delete(iid)
                app.rutas_reales_tree.pop(iid, None)
            app.actualizar_estado_ui(f"🗑️ Eliminado(s) {len(inexistentes)} registro(s) inexistente(s) de la lista.")

    if not existentes:
        return

    mostrar_overlay(app, "Reanalizando seleccionados", f"Analizando {len(existentes)} archivo(s)...")
    def _run():
        rep = 0
        try:
            for iid, ruta in existentes:
                nombre = os.path.basename(ruta)
                actualizar_overlay(app, f"Reanalizando {nombre}...")
                tam_act = os.path.getsize(ruta)
                pct_aud = -1 if app.var_porcentaje.get() in ("Fast", "Turbo") else int(app.var_porcentaje.get())
                seg_aud = int(app.var_segundos.get())
                hw_aud = None if app.var_hwaccel.get() == "none" else app.var_hwaccel.get()
                ign_aud = bool(app.var_ignorar_micro.get())

                res = analizar_video_individual(ruta, tam_act, pct_aud, seg_aud, hw_aud, ign_aud, threading.Event())
                if res:
                    _, t_re, est_re, det_re = res
                    app.db.guardar_resultado(ruta, t_re, est_re, det_re)
                    if est_re == "OK":
                        rep += 1
                        app.root.after(0, lambda i=iid: app.tree.delete(i) if app.tree.exists(i) else None)
                    else:
                        app.root.after(0, lambda i=iid, e=est_re, tm=t_re, r=censurar_ruta(ruta), d=det_re: (
                            app.tree.item(i, values=(formatear_estado_visual(e, d), formatear_tamano(tm), formatear_duracion_columna(d), r, d), tags=(clasificar_severidad(e, d),))
                            if app.tree.exists(i) else None
                        ))
        except Exception as ex:
            app.root.after(0, lambda e=str(ex): messagebox.showerror("Error al reanalizar", e))
        finally:
            ocultar_overlay(app)

        app.actualizar_estado_ui(f"Reanálisis completado: {rep}/{len(existentes)} reparado(s).")
    threading.Thread(target=_run, daemon=True).start()
# === FIN ACCIÓN ===

def lanzar_reanalisis_postcreditos_hilo(app, items):
    if not items:
        return
    from motor_ffmpeg import analizar_postcreditos_detallado
    mostrar_overlay(app, "Reanálisis avanzado post-créditos", f"Analizando negro y tramos en {len(items)} archivo(s)...")

    def _run():
        procesados = 0
        no_disp = 0
        informes = []
        try:
            for iid, ruta in items:
                nombre = os.path.basename(ruta)
                if not os.path.exists(ruta):
                    no_disp += 1
                    continue
                actualizar_overlay(app, f"Midiendo tramos en negro post-audio en {nombre}...")
                res_pc = analizar_postcreditos_detallado(ruta)
                if not res_pc:
                    continue
                procesados += 1
                if not res_pc.get("tiene_tramo"):
                    informes.append(f"• {nombre}: {res_pc['resumen']}")
                    continue

                diag_nuevo = res_pc["diag"]
                informes.append(f"• {nombre}:\n   {diag_nuevo}")

                # Actualizar el detalle en tabla y base de datos conservando la parte inicial de Audio [...] incompleto
                prev_map = app.db.obtener_analizados()
                norm_r = os.path.normpath(ruta)
                tam_act = os.path.getsize(ruta) if os.path.exists(ruta) else -1
                est_act = prev_map[norm_r][1] if norm_r in prev_map else "CON_ERRORES"
                det_ant = prev_map[norm_r][2] if norm_r in prev_map else ""

                if "Post-audio:" in det_ant:
                    det_upd = re.sub(r"Post-audio:.*$", diag_nuevo, det_ant)
                elif det_ant:
                    det_upd = f"{det_ant} | {diag_nuevo}"
                else:
                    det_upd = diag_nuevo

                app.db.guardar_resultado(ruta, tam_act, est_act, det_upd)
                app.root.after(0, lambda i=iid, e=est_act, t=tam_act, r=censurar_ruta(ruta), d=det_upd: (
                    app.tree.item(i, values=(formatear_estado_visual(e, d), formatear_tamano(t), formatear_duracion_columna(d), r, d), tags=(clasificar_severidad(e, d),))
                    if app.tree.exists(i) else None
                ))
        except subprocess.TimeoutExpired:
            informes.append("⚠️ Tiempo de espera agotado (TimeoutExpired) en FFmpeg.")
        except Exception as ex:
            informes.append(f"⚠️ Error: {str(ex)[:200]}")
        finally:
            ocultar_overlay(app)

        app.actualizar_estado_ui(f"Reanálisis post-créditos completado: {procesados}/{len(items)} analizado(s).")
        if informes or no_disp > 0:
            resumen = "\n\n".join(informes[:12])
            if no_disp > 0:
                resumen += f"\n\n⚠️ {no_disp} archivo(s) no disponible(s) en disco."
            app.root.after(0, lambda m=resumen: messagebox.showinfo("Resultado Reanálisis Post-Créditos", m or "Sin datos."))

    threading.Thread(target=_run, daemon=True).start()
