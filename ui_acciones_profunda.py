import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from tkinter import messagebox
from config_db import (
    censurar_ruta,
    clasificar_severidad,
    formatear_duracion_columna,
    formatear_estado_visual,
    formatear_tamano,
)
from motor_ffmpeg import (
    analizar_video_individual,
    obtener_duracion_real_frames,
    obtener_duracion_stream,
    subprocess_flags,
)
from ui_overlay import actualizar_overlay, mostrar_overlay, ocultar_overlay
from utilidades_reparacion import _validar_y_reemplazar_con_bak

def _buscar_mkvmerge():
    ruta_path = shutil.which("mkvmerge")
    if ruta_path:
        return ruta_path
    base_dir = os.path.dirname(os.path.abspath(sys.executable if getattr(sys, "frozen", False) else __file__))
    candidatos = [
        os.path.join(base_dir, "mkvmerge.exe"),
        os.path.join(base_dir, "mkvmerge"),
        r"C:\Program Files\MKVToolNix\mkvmerge.exe",
        r"C:\Program Files (x86)\MKVToolNix\mkvmerge.exe",
    ]
    for cand in candidatos:
        if os.path.isfile(cand):
            return cand
    return None

def lanzar_reparacion_profunda_hilo(app, rutas):
    rutas = [r for r in (rutas or []) if r and os.path.exists(r)]
    if not rutas:
        messagebox.showwarning("Archivo no disponible", "Ninguno de los archivos seleccionados existe actualmente en el disco.")
        return
    if not rutas:
        return
    ruta_mkvmerge = _buscar_mkvmerge()
    if not ruta_mkvmerge:
        messagebox.showwarning(
            "MKVToolNix (mkvmerge) necesario",
            "Para reconstruir vídeos con B-frames sin desordenar fotogramas es necesario tener instalado MKVToolNix (mkvmerge.exe).\n\n"
            "Instala MKVToolNix o coloca mkvmerge.exe en la misma carpeta del programa y vuelve a intentarlo."
        )
        return

    if not messagebox.askyesno(
        "Confirmar Reparación Profunda",
        f"Se va a reconstruir el contenedor y marcas de tiempo de {len(rutas)} archivo(s) usando MKVToolNix (mkvmerge).\n\n"
        "• Se conservarán idiomas, subtítulos (incluidos PGS) y fuentes adjuntas.\n"
        "• Cada archivo original se conservará como copia de seguridad (.bak sin sobrescribir).\n\n"
        "¿Deseas continuar?"
    ):
        return

    mostrar_overlay(app, "Reparando videos muy rotos", f"Reconstruyendo contenedor ({len(rutas)} archivo)...")
    def _run():
        import tempfile
        reparados = 0
        fallos_rep = list()
        temp_dir = tempfile.gettempdir()
        try:
            for ruta_video in rutas:
                nombre = os.path.basename(ruta_video)
                actualizar_overlay(app, f"Analizando flujos de {nombre}...")

                res = subprocess.run(
                    ["ffprobe", "-v", "error", "-show_entries", "format=duration:stream=index,codec_type,codec_name,r_frame_rate,duration:stream_tags=DURATION,language,title", "-of", "json", ruta_video],
                    capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=25, creationflags=subprocess_flags()
                )
                datos = json.loads(res.stdout or "{}")
                streams = datos.get("streams", list())
                videos = [s for s in streams if s.get("codec_type") == "video"]
                audios = [s for s in streams if s.get("codec_type") == "audio"]

                if not videos:
                    fallos_rep.append(f"{nombre}: sin pista de vídeo")
                    continue

                v_codec = videos[0].get("codec_name", "h264")
                fps = videos[0].get("r_frame_rate", "24000/1001")
                if not fps or fps == "0/0":
                    fps = "24000/1001"

                dur_cont = float(datos.get("format", {}).get("duration", 0))
                durs_a = [obtener_duracion_stream(a) for a in audios if obtener_duracion_stream(a) > 0]
                dur_v_st = obtener_duracion_stream(videos[0])
                if dur_v_st > 10:
                    dur_obj = dur_v_st
                elif durs_a:
                    dur_obj = min(durs_a)
                else:
                    dur_obj = dur_cont

                ext_raw = {"hevc": ".hevc", "h265": ".hevc", "mpeg4": ".m4v", "mpeg2video": ".m2v"}.get(v_codec, ".h264")
                pid = os.getpid()
                raw_v = os.path.join(temp_dir, f"rep_raw_{pid}{ext_raw}")
                tmp_mkv = os.path.join(temp_dir, f"rep_mkv_{pid}.mkv")
                tmp_out = os.path.join(os.path.dirname(ruta_video), f"TEMP_REPARADO_{os.path.splitext(nombre)[0]}.mkv")

                for p_clean in (raw_v, tmp_mkv, tmp_out):
                    if os.path.exists(p_clean):
                        try: os.remove(p_clean)
                        except Exception: pass

                # 1. Extraer flujo crudo de vídeo
                actualizar_overlay(app, f"[1/3] Extrayendo flujo crudo ({v_codec}) de {nombre}...")
                r1 = subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", ruta_video, "-map", "0:v:0", "-c:v", "copy", raw_v], capture_output=True, text=True, timeout=180, creationflags=subprocess_flags())
                if r1.returncode != 0 or not os.path.exists(raw_v):
                    fallos_rep.append(f"{nombre}: fallo extrayendo flujo {v_codec}")
                    continue

                # 2. Extraer audios, subtítulos y fuentes con FFmpeg (-err_detect ignore_err) para saltar cabeceras EBML rotas y unir con mkvmerge
                tmp_aud_subs = os.path.join(temp_dir, f"rep_as_{pid}.mkv")
                if os.path.exists(tmp_aud_subs):
                    try: os.remove(tmp_aud_subs)
                    except Exception: pass

                actualizar_overlay(app, f"[2/3] Rescatando audios/subtítulos y reconstruyendo con mkvmerge ({fps}p) {nombre}...")
                r_as = subprocess.run(
                    ["ffmpeg", "-y", "-v", "error", "-err_detect", "ignore_err", "-i", ruta_video, "-vn", "-map", "0:a?", "-map", "0:s?", "-map", "0:t?", "-map_metadata", "0", "-map_chapters", "0", "-c", "copy", tmp_aud_subs],
                    capture_output=True, text=True, timeout=180, creationflags=subprocess_flags()
                )

                if r_as.returncode == 0 and os.path.exists(tmp_aud_subs):
                    cmd_mkv = [ruta_mkvmerge, "-o", tmp_mkv, "--default-duration", f"0:{fps}p", raw_v, tmp_aud_subs]
                else:
                    cmd_mkv = [ruta_mkvmerge, "-o", tmp_mkv, "--default-duration", f"0:{fps}p", raw_v, "-D", ruta_video]

                r_mkv = subprocess.run(cmd_mkv, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=240, creationflags=subprocess_flags())
                for p_tmp in (raw_v, tmp_aud_subs):
                    if os.path.exists(p_tmp):
                        try: os.remove(p_tmp)
                        except Exception: pass

                if r_mkv.returncode not in (0, 1) or not os.path.exists(tmp_mkv):
                    err_m = (r_mkv.stdout or r_mkv.stderr or "Error mkvmerge")[:200]
                    fallos_rep.append(f"{nombre}: {err_m}")
                    continue

                # 3. Si el contenedor o audio sobrante dura más que dur_obj, recortar exacto con ffmpeg -t
                actualizar_overlay(app, f"[3/3] Ajustando duración final y verificando {nombre}...")
                if dur_obj > 10 and dur_cont > (dur_obj + 3.0):
                    cmd_cut = ["ffmpeg", "-y", "-v", "error", "-i", tmp_mkv, "-t", f"{dur_obj:.2f}", "-map", "0", "-map_metadata", "0", "-map_chapters", "0", "-c", "copy", tmp_out]
                    r_cut = subprocess.run(cmd_cut, capture_output=True, text=True, timeout=180, creationflags=subprocess_flags())
                    if os.path.exists(tmp_mkv):
                        try: os.remove(tmp_mkv)
                        except Exception: pass
                    if r_cut.returncode != 0 or not os.path.exists(tmp_out):
                        fallos_rep.append(f"{nombre}: error recortando duración final tras mkvmerge")
                        continue
                else:
                    shutil.move(tmp_mkv, tmp_out)

                ok_val, info_val = _validar_y_reemplazar_con_bak(ruta_video, tmp_out, dur_obj)
                if ok_val:
                    reparados += 1
                else:
                    if os.path.exists(tmp_out):
                        try: os.remove(tmp_out)
                        except Exception: pass
                    fallos_rep.append(f"{nombre}: {info_val}")
        finally:
            ocultar_overlay(app)

        app.actualizar_estado_ui(f"Reparación profunda completada: {reparados}/{len(rutas)} archivo(s) reconstruidos.")
        if reparados > 0 or fallos_rep:
            resumen = f"✅ Reconstruidos con éxito: {reparados} archivo(s) (originales guardados como .bak)."
            if fallos_rep:
                resumen += "\n\n❌ No se pudieron reconstruir:\n" + "\n".join(f"  • {x}" for x in fallos_rep[:10])
            app.root.after(0, lambda m=resumen: messagebox.showinfo("Resultado de Reparación Profunda", m))
    threading.Thread(target=_run, daemon=True).start()
# === FIN ACCIÓN ===
