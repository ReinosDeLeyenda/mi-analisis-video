from motor_streams import detectar_saltos_tiempo
from config_db import FALSOS_POSITIVOS, MICRO_ERRORES_AUDIO
from pathlib import Path
import tempfile
import json
import math
import os
import re
import struct
import subprocess
from PIL import Image, ImageDraw
from config_db import fmt_hms
from motor_ffmpeg import (
    obtener_duracion_real_audio,
    obtener_duracion_stream,
    subprocess_flags,
)

def generar_mapa_video(ruta_video, duracion_seg, stream_v=None):
    if not stream_v:
        try:
            rp = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=codec_name,width,height", "-of", "json", ruta_video], capture_output=True, text=True, timeout=10, creationflags=subprocess_flags())
            st_l = json.loads(rp.stdout or "{}").get("streams", [])
            stream_v = st_l[0] if st_l else {}
        except Exception:
            stream_v = {}
    codec_v = stream_v.get("codec_name", "video").upper()
    w_v = stream_v.get("width", "")
    h_v = stream_v.get("height", "")
    res_str = f"{w_v}x{h_v}" if (w_v and h_v) else ""
    etiqueta = f"{codec_v} {res_str}".strip()

    if duracion_seg <= 0:
        return {"etiqueta": etiqueta, "segmentos": [(0.0, 1.0, True)]}

    cmd = ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "packet=pts_time", "-of", "default=noprint_wrappers=1:nokey=1", ruta_video]
    pts_list = []
    try:
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=25, creationflags=subprocess_flags())
        for ln in (res.stdout or "").splitlines():
            try:
                pts_list.append(float(ln.strip()))
            except ValueError:
                pass
    except Exception:
        pass

    if not pts_list:
        return {"etiqueta": etiqueta, "segmentos": [(0.0, duracion_seg, True)]}

    pts_list.sort()
    fin_real_v = pts_list[-1]
    segmentos = []

    prev_t = pts_list[0]
    ini_bloque = 0.0 if prev_t <= 2.0 else prev_t
    if prev_t > 2.0:
        segmentos.append((0.0, prev_t, False))

    for t in pts_list[1:]:
        if (t - prev_t) > 2.0:
            segmentos.append((ini_bloque, prev_t, True))
            segmentos.append((prev_t, t, False))
            ini_bloque = t
        prev_t = t

    corte_negro = fin_real_v
    if fin_real_v > 30:
        # Comprobar desde atrás hacia adelante (99%, 96%, 92%, 85%) para no confundir un fundido intermedio con el fin real
        for pct_chk in (0.99, 0.96, 0.92, 0.85):
            t_chk = fin_real_v * pct_chk
            cmd_b = ["ffmpeg", "-v", "info", "-ss", f"{t_chk:.2f}", "-i", ruta_video, "-frames:v", "1", "-vf", "blackframe=amount=98:threshold=32", "-f", "null", "-"]
            try:
                rb = subprocess.run(cmd_b, capture_output=True, text=True, timeout=8, creationflags=subprocess_flags())
                if "pblack:" in (rb.stderr or ""):
                    corte_negro = t_chk
                else:
                    break
            except Exception:
                break

    if corte_negro > ini_bloque:
        segmentos.append((ini_bloque, corte_negro, True))
    if duracion_seg > corte_negro:
        segmentos.append((corte_negro, duracion_seg, False))

    return {"etiqueta": etiqueta, "segmentos": segmentos}
def preparar_datos_ondas(videos, ignorar_micro, cb_progreso=None):
    resultados_por_video = []
    temp_dir = tempfile.gettempdir()
    ancho_w = 2400

    for idx, vid in enumerate(videos):
        nombre = os.path.basename(vid)
        if cb_progreso:
            cb_progreso(f"Extrayendo pistas de {nombre}...")

        duracion_seg = 0.0
        pistas_audio = []
        try:
            res_info = subprocess.run(
                ["ffprobe", "-v", "error", "-show_entries", "format=duration:stream=index,codec_name,duration:stream_tags=language,DURATION", "-select_streams", "a", "-of", "json", vid],
                capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=15, creationflags=subprocess_flags()
            )
            data_info = json.loads(res_info.stdout or "{}")
            duracion_seg = float(data_info.get("format", {}).get("duration", 0))
            pistas_audio = data_info.get("streams", [])
        except Exception:
            pass

        if not pistas_audio:
            resultados_por_video.append((vid, nombre, duracion_seg, [], []))
            continue

        alto_pista = max(130, min(260, int(440 / len(pistas_audio))))
        saltos_vid = detectar_saltos_tiempo(vid, umbral_seg=15.0) if Path(vid).suffix.lower() != ".avi" else []

        pistas_render = []
        for a_idx, stream in enumerate(pistas_audio):
            idioma = stream.get("tags", {}).get("language", "desconocido").upper()
            codec = stream.get("codec_name", "audio")
            if cb_progreso:
                cb_progreso(f"Dibujando onda Pista #{a_idx + 1} [{idioma}] de {nombre}...")

            dur_pista = obtener_duracion_stream(stream)
            es_corta = (duracion_seg > 0 and 0 < dur_pista < (duracion_seg - 120))
            ancho_render = max(20, int(ancho_w * (dur_pista / duracion_seg))) if es_corta else ancho_w
            color_onda = "#d9534f" if es_corta else "#1f77b4"

            img_path = os.path.join(temp_dir, f"onda_bg_{idx}_a{a_idx}_{os.getpid()}.png")
            cmd_wave = [
                "ffmpeg", "-y", "-v", "error", "-stats", "-stats_period", "1",
                "-i", vid,
                "-filter_complex", f"[0:a:{a_idx}]aformat=channel_layouts=mono,showwavespic=s={ancho_render}x{alto_pista}:colors={color_onda}:scale=sqrt",
                "-frames:v", "1", img_path
            ]
            tiempos_fallo = []
            ok_wave = False
            try:
                res = subprocess.run(cmd_wave, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120, creationflags=subprocess_flags())
                ok_wave = (res.returncode == 0 and os.path.exists(img_path))
                if ok_wave and duracion_seg > 0:
                    ultimo_t = 0.0
                    ignorados = FALSOS_POSITIVOS + (MICRO_ERRORES_AUDIO if ignorar_micro else ())
                    for linea in (res.stderr or "").splitlines():
                        m_time = re.search(r"time=(\d+):(\d+):(\d+\.\d+)", linea)
                        if m_time:
                            ultimo_t = int(m_time.group(1))*3600 + int(m_time.group(2))*60 + float(m_time.group(3))
                        elif linea.strip() and not linea.startswith("frame=") and not linea.startswith("size=") and not any(fp in linea for fp in ignorados):
                            tiempos_fallo.append(ultimo_t)
            except Exception:
                ok_wave = False

            pistas_render.append({
                "a_idx": a_idx, "idioma": idioma, "codec": codec,
                "img_path": img_path if (ok_wave) else None,
                "alto_pista": alto_pista, "dur_pista": dur_pista, "es_corta": es_corta,
                "tiempos_fallo": sorted(set(int(t) for t in tiempos_fallo))
            })

        mapa_vid = generar_mapa_video(vid, duracion_seg)
        resultados_por_video.append((vid, nombre, duracion_seg, pistas_render, saltos_vid, mapa_vid))

    return resultados_por_video, ancho_w
