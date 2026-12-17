from utilidades_reparacion import _validar_y_reemplazar_con_bak
from ui_acciones_analisis import lanzar_reanalisis_hilo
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


def lanzar_pegar_audio_hilo(app, ruta_video):
    if not ruta_video or not os.path.exists(ruta_video):
        messagebox.showwarning("Archivo no disponible", "El archivo seleccionado ya no existe o la unidad está desconectada.")
        return
    nombre = os.path.basename(ruta_video)
    mostrar_overlay(app, "Pegando pista de audio", f"Analizando pistas en {nombre}...")
    def _run():
        salida = ""
        try:
            res = subprocess.run(
                ["ffprobe", "-v", "error", "-show_entries", "format=duration:stream=index,codec_type,codec_name,sample_rate,channels,duration:stream_tags=DURATION,language,title", "-of", "json", ruta_video],
                capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=20, creationflags=subprocess_flags()
            )
            datos = json.loads(res.stdout or "{}")
            dur_total = float(datos.get("format", {}).get("duration", 0))
            audios = [s for s in datos.get("streams", list()) if s.get("codec_type") == "audio"]

            if len(audios) < 2:
                ocultar_overlay(app)
                app.root.after(0, lambda: messagebox.showwarning("No compatible", "Este video necesita al menos 2 pistas de audio."))
                return

            durs = [obtener_duracion_stream(a) for a in audios]
            dur_max_ref = max([dur_total] + [d for d in durs if d > 0])

            # Identificar la primera pista incompleta (< dur_max_ref - 3s) y todas las pistas completas disponibles
            pista_corta = None
            dur_corta = 0.0
            for idx_a, d_a in enumerate(durs):
                if 0 < d_a < (dur_max_ref - 3.0):
                    pista_corta = idx_a
                    dur_corta = d_a
                    break

            if pista_corta is None:
                ocultar_overlay(app)
                app.root.after(0, lambda: messagebox.showinfo("Audio completo", "Todas las pistas de audio cubren ya prácticamente todo el episodio."))
                return

            cands_completas = [idx_a for idx_a, d_a in enumerate(durs) if idx_a != pista_corta and d_a >= (dur_max_ref - 3.0)]
            if not cands_completas:
                cands_completas = [idx_a for idx_a, d_a in enumerate(durs) if idx_a != pista_corta and d_a > dur_corta + 3.0]

            if not cands_completas:
                ocultar_overlay(app)
                app.root.after(0, lambda: messagebox.showwarning("Sin pista completa", "No se encontró ninguna otra pista de audio más larga para rellenar el tramo faltante."))
                return

            # Si hay más de 1 pista candidata, analizar idioma/música/códec y dejar elegir al usuario
            if len(cands_completas) > 1:
                actualizar_overlay(app, f"Analizando idioma y códec de pistas en {nombre}...")
                mejor_idx, detalles_d, motivo_g = analizar_mejor_pista_donante(ruta_video, pista_corta, cands_completas, dur_corta, dur_max_ref)
                ocultar_overlay(app)
                elegido = _elegir_pista_donante_ui(app, nombre, pista_corta, detalles_d, mejor_idx, motivo_g)
                if elegido is None:
                    return
                pista_fuente = elegido
                mostrar_overlay(app, "Pegando pista de audio", f"Uniendo Pista {pista_corta + 1} + Pista {pista_fuente + 1}...")
            else:
                pista_fuente = cands_completas[0]

            punto_corte = max(0.0, dur_corta - 1.0)
            sr = audios[pista_corta].get("sample_rate", "48000")
            canales = str(audios[pista_corta].get("channels", 2))
            layout = "stereo" if canales == "2" else ("5.1" if canales == "6" else "stereo")

            base, _ = os.path.splitext(ruta_video)
            salida = f"{base}_audio_reparado.mkv"
            if os.path.exists(salida):
                cnt = 1
                while os.path.exists(f"{base}_audio_reparado_{cnt}.mkv"):
                    cnt += 1
                salida = f"{base}_audio_reparado_{cnt}.mkv"

            actualizar_overlay(app, f"Uniendo Pista {pista_corta + 1} + Pista {pista_fuente + 1} desde {int(punto_corte//60)}:{int(punto_corte%60):02d}...")

            filtro = (
                f"[0:a:{pista_corta}]atrim=0:{punto_corte},asetpts=PTS-STARTPTS,aresample={sr}:async=1,aformat=channel_layouts={layout}[a1];"
                f"[0:a:{pista_fuente}]atrim=start={punto_corte},asetpts=PTS-STARTPTS,aresample={sr}:async=1,aformat=channel_layouts={layout}[a2];"
                f"[a1][a2]concat=n=2:v=0:a=1[aout]"
            )

            # Conservar TODAS las pistas de audio (1, 2, 3, 4...), subtítulos, fuentes (0:t?) y metadatos en su orden original
            map_args = ["-map", "0:v", "-map_metadata", "0", "-map_chapters", "0", "-c:v", "copy"]
            for i_aud, st_aud in enumerate(audios):
                if i_aud == pista_corta:
                    map_args.extend(["-map", "[aout]", f"-c:a:{i_aud}", "ac3", f"-b:a:{i_aud}", "384k"])
                    tags_c = st_aud.get("tags", {})
                    if tags_c.get("language"):
                        map_args.extend([f"-metadata:s:a:{i_aud}", f"language={tags_c['language']}"])
                    if tags_c.get("title"):
                        map_args.extend([f"-metadata:s:a:{i_aud}", f"title={tags_c['title']}"])
                else:
                    map_args.extend(["-map", f"0:a:{i_aud}", f"-c:a:{i_aud}", "copy"])

            map_args.extend(["-map", "0:s?", "-map", "0:t?", "-c:s", "copy", "-disposition:a:0", "default"])

            cmd = ["ffmpeg", "-y", "-v", "error", "-i", ruta_video, "-filter_complex", filtro] + map_args + [salida]
            res_ff = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300, creationflags=subprocess_flags())
            ocultar_overlay(app)

            if res_ff.returncode == 0 and os.path.exists(salida) and os.path.getsize(salida) > 10240:
                app.actualizar_estado_ui(f"Audio pegado correctamente: {os.path.basename(salida)}")
                app.root.after(0, lambda s=salida: messagebox.showinfo("Audio Reparado", f"Creado conservando todas las pistas ({len(audios)} audios), subtítulos y fuentes:\n{censurar_ruta(s)}"))
            else:
                if salida and os.path.exists(salida):
                    try: os.remove(salida)
                    except Exception: pass
                err = (res_ff.stderr or "").strip()[:300]
                app.root.after(0, lambda e=err: messagebox.showerror("Error FFmpeg", f"No se pudo unir el audio:\n{e}"))
        except subprocess.TimeoutExpired:
            ocultar_overlay(app)
            if salida and os.path.exists(salida):
                try: os.remove(salida)
                except Exception: pass
            app.root.after(0, lambda: messagebox.showerror("Tiempo de espera agotado", "FFmpeg tardó demasiado uniendo las pistas de audio (TimeoutExpired)."))
        except Exception as ex:
            ocultar_overlay(app)
            if salida and os.path.exists(salida):
                try: os.remove(salida)
                except Exception: pass
            app.root.after(0, lambda e=str(ex): messagebox.showerror("Error", e))
    threading.Thread(target=_run, daemon=True).start()
# === FIN ACCIÓN ===





def lanzar_comparar_eliminar_pistas_hilo(app, ruta_video):
    if not ruta_video or not os.path.exists(ruta_video):
        messagebox.showwarning("Archivo no disponible", "El archivo seleccionado ya no existe o la unidad está desconectada.")
        return
    from config_db import fmt_hms
    from motor_ffmpeg import analizar_pistas_duplicadas_vocal
    nombre = os.path.basename(ruta_video)
    n_muestras = int(app.config.get("muestras_vocales", 5) or 5)
    mostrar_overlay(app, "Analizando similitud vocal de pistas", f"Extrayendo {n_muestras} muestras vocales (300-3400 Hz) en {nombre}...")

    def _run():
        try:
            res = analizar_pistas_duplicadas_vocal(ruta_video, n_muestras)
            ocultar_overlay(app)
            pistas = res.get("pistas", [])
            comps = res.get("comparativas", [])
            cands = res.get("candidatas_borrar", [])

            if len(pistas) < 2:
                app.root.after(0, lambda: messagebox.showinfo("Audio único", "Este archivo tiene menos de 2 pistas de audio."))
                return

            lineas = [f"Archivo: {nombre}", f"Muestras vocales analizadas: {n_muestras} tramos por pista\n", "=== PISTAS DETECTADAS ==="]
            for p in pistas:
                tit = f" ({p['title']})" if p["title"] else ""
                lineas.append(f"  Audio #{p['idx']+1} [0:a:{p['idx']}]: {p['codec']} {p['ch']}ch | Idioma: {p['lang']}{tit} | Duración real: {fmt_hms(p['dur'])}")

            lineas.append("\n=== SIMILITUD VOCAL (300 Hz - 3400 Hz) ===")
            for i, j, sim in comps:
                etq = "🔴 COPIA IDÉNTICA" if sim >= 92.0 else ("🟡 MISMO IDIOMA" if sim >= 80.0 else "🟢 DISTINTO IDIOMA")
                lineas.append(f"  Audio #{i+1} vs Audio #{j+1}: {sim:5.1f}% -> {etq}")

            informe = "\n".join(lineas)

            if cands:
                idx_mala, idx_buena, sim_c = cands[0]
                def _preguntar_borrar():
                    msg = (
                        f"{informe}\n\n"
                        f"💡 RECOMENDACIÓN AUTOMÁTICA:\n"
                        f"La pista Audio #{idx_mala+1} ({pistas[idx_mala]['lang']}, {fmt_hms(pistas[idx_mala]['dur'])}) es una copia duplicada ({sim_c:.1f}%) de Audio #{idx_buena+1} ({pistas[idx_buena]['lang']}, {fmt_hms(pistas[idx_buena]['dur'])}).\n\n"
                        f"¿Quieres ELIMINAR la pista duplicada incompleta (Audio #{idx_mala+1}) ahora mismo sin recodificar?"
                    )
                    if messagebox.askyesno("Pista Duplicada Rota Detectada", msg):
                        _ejecutar_borrado_pista(app, ruta_video, idx_mala)
                app.root.after(0, _preguntar_borrar)
            else:
                app.root.after(0, lambda: messagebox.showinfo("Análisis Vocal de Pistas", informe))
        except Exception as ex:
            ocultar_overlay(app)
            app.root.after(0, lambda e=str(ex): messagebox.showerror("Error en análisis vocal", str(e)))

    threading.Thread(target=_run, daemon=True).start()
# === FIN ACCIÓN ===


def _ejecutar_borrado_pista(app, ruta_video, idx_a_borrar):
    nombre = os.path.basename(ruta_video)
    mostrar_overlay(app, "Eliminando pista duplicada", f"Eliminando Audio #{idx_a_borrar+1} de {nombre} (-c copy)...")
    def _worker():
        temp_out = os.path.join(os.path.dirname(ruta_video), f"TEMP_DELA_{nombre}")
        try:
            dur_orig = 0.0
            try:
                rp_d = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "default=noprint_wrappers=1:nokey=1", ruta_video], capture_output=True, text=True, timeout=15, creationflags=subprocess_flags())
                dur_orig = float((rp_d.stdout or "0").strip())
            except Exception:
                pass
            cmd = ["ffmpeg", "-y", "-v", "error", "-i", ruta_video, "-map", "0", "-map", f"-0:a:{idx_a_borrar}", "-c", "copy", temp_out]
            res = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300, creationflags=subprocess_flags())
            if res.returncode == 0 and os.path.exists(temp_out):
                ok_b, info_b = _validar_y_reemplazar_con_bak(ruta_video, temp_out, dur_orig)
                if ok_b:
                    app.root.after(0, lambda: messagebox.showinfo("Pista Eliminada", f"Se ha eliminado correctamente la pista duplicada Audio #{idx_a_borrar+1} (original guardado como .bak).\n\nSe reanalizará el archivo ahora."))
                    lanzar_reanalisis_hilo(app, [(k, v) for k, v in app.rutas_reales_tree.items() if v == ruta_video])
                else:
                    app.root.after(0, lambda e=info_b: messagebox.showerror("Validación fallida", f"No se reemplazó el archivo:\n{e}"))
            else:
                err_t = (res.stderr or "Error desconocido")[:300]
                app.root.after(0, lambda e=err_t: messagebox.showerror("Error FFmpeg", f"No se pudo eliminar la pista:\n{e}"))
        except subprocess.TimeoutExpired:
            app.root.after(0, lambda: messagebox.showerror("Tiempo de espera agotado", f"FFmpeg tardó demasiado eliminando la pista de {nombre} (TimeoutExpired)."))
        except Exception as ex:
            app.root.after(0, lambda e=str(ex): messagebox.showerror("Error al eliminar pista", e))
        finally:
            ocultar_overlay(app)
            if os.path.exists(temp_out):
                try:
                    time.sleep(0.3)
                    os.remove(temp_out)
                except Exception:
                    pass
    threading.Thread(target=_worker, daemon=True).start()

def _elegir_pista_donante_ui(app, nombre_vid, idx_corta, detalles, mejor_idx, motivo_ganador):
    res_sel = [None]
    ev = threading.Event()

    def _abrir():
        win = tk.Toplevel(app.root)
        win.title("🔗 Elegir pista de audio para rellenar")
        win.geometry("620x320")
        win.transient(app.root)
        win.grab_set()

        frm = ttk.Frame(win, padding="14")
        frm.pack(fill=tk.BOTH, expand=True)

        ttk.Label(frm, text=f"Archivo: {nombre_vid}", font=("Segoe UI", 9, "bold")).pack(anchor="w")
        ttk.Label(frm, text=f"La pista Audio #{idx_corta+1} está incompleta y hay varias pistas completas disponibles:", font=("Segoe UI", 9)).pack(anchor="w", pady=(2, 6))

        lbl_rec = ttk.Label(frm, text=f"💡 Sugerencia automática: Audio #{mejor_idx+1} ({motivo_ganador})", font=("Segoe UI", 8.5, "bold"), foreground="#1f77b4")
        lbl_rec.pack(anchor="w", pady=(0, 8))

        var_opcion = tk.IntVar(value=mejor_idx)
        for d in detalles:
            tit = f" [{d['title']}]" if d["title"] else ""
            marca = " ⭐ RECOMENDADA" if d["idx"] == mejor_idx else ""
            texto_rb = f"Audio #{d['idx']+1} ({d['lang'].upper()}{tit} | {d['codec']} {d['ch']}ch) — {d['motivo']}{marca}"
            ttk.Radiobutton(frm, text=texto_rb, variable=var_opcion, value=d["idx"]).pack(anchor="w", pady=3)

        btn_f = ttk.Frame(frm)
        btn_f.pack(fill=tk.X, pady=(14, 0))

        def _ok():
            res_sel[0] = var_opcion.get()
            win.destroy()
            ev.set()

        def _cancel():
            res_sel[0] = None
            win.destroy()
            ev.set()

        win.protocol("WM_DELETE_WINDOW", _cancel)
        ttk.Button(btn_f, text="✅ Usar pista seleccionada", command=_ok).pack(side=tk.LEFT, padx=(0, 8))
        ttk.Button(btn_f, text="Cancelar", command=_cancel).pack(side=tk.RIGHT)
        win.bind("<Return>", lambda e: _ok())

    app.root.after(0, _abrir)
    ev.wait()
    return res_sel[0]