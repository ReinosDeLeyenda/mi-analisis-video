import json
import os
import re
import subprocess
import tempfile
from pathlib import Path
from config_db import FALSOS_POSITIVOS, MICRO_ERRORES_AUDIO, fmt_hms

def subprocess_flags():
    return subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0

def obtener_duracion_stream(stream):
    if "duration" in stream:
        try:
            return float(stream["duration"])
        except Exception:
            pass
    tag_d = stream.get("tags", {}).get("DURATION", "")
    if ":" in tag_d:
        try:
            p = tag_d.split(":")
            return int(p[0]) * 3600 + int(p[1]) * 60 + float(p[2])
        except Exception:
            pass
    return 0.0

def detectar_saltos_tiempo(ruta_video, umbral_seg=20.0):
    saltos = []
    cmd = [
        "ffprobe", "-v", "error", "-select_streams", "v:0",
        "-skip_frame", "nokey", "-show_entries", "packet=pts_time",
        "-of", "csv=p=0", ruta_video
    ]
    try:
        res = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30, creationflags=subprocess_flags())
        if res.returncode != 0:
            return saltos
        tiempos = [float(l.strip().rstrip(",")) for l in (res.stdout or "").splitlines() if l.strip().rstrip(",") not in ("", "N/A")]
        tiempos.sort()
        for i in range(1, len(tiempos)):
            diff = tiempos[i] - tiempos[i - 1]
            if diff > umbral_seg:
                saltos.append((tiempos[i - 1], tiempos[i], diff))
    except Exception:
        pass
    return saltos

def detectar_saltos_audio(ruta_video, umbral_seg=15.0):
    saltos = []
    cmd = [
        "ffprobe", "-v", "error", "-select_streams", "a:0",
        "-show_entries", "packet=pts_time", "-of", "csv=p=0", ruta_video
    ]
    try:
        res = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30, creationflags=subprocess_flags())
        if res.returncode != 0:
            return saltos
        prev_t = None
        for linea in (res.stdout or "").splitlines()[::25]:
            val = linea.strip().rstrip(",")
            if not val or val == "N/A":
                continue
            try:
                t = float(val)
            except ValueError:
                continue
            if prev_t is not None:
                diff = t - prev_t
                if diff > umbral_seg or diff < -2.0:
                    saltos.append((prev_t, t, diff))
            prev_t = t
    except Exception:
        pass
    return saltos

def obtener_duracion_real_frames(ruta_video, r_frame_rate):
    try:
        num, den = r_frame_rate.split("/")
        fps = float(num) / float(den) if float(den) > 0 else 0.0
    except Exception:
        fps = 0.0
    if fps <= 0:
        return 0.0, 0
    cmd = ["ffprobe", "-v", "error", "-select_streams", "v:0", "-count_packets", "-show_entries", "stream=nb_read_packets", "-of", "default=noprint_wrappers=1:nokey=1", ruta_video]
    try:
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=25, creationflags=subprocess_flags())
        pkts = int((res.stdout or "0").strip())
        if pkts > 0:
            return pkts / fps, pkts
    except Exception:
        pass
    return 0.0, 0
def analizar_contenido_post_audio(ruta_video, punto_corte, duracion_total):
    tramo = duracion_total - punto_corte
    if tramo < 15:
        return ""
    puntos = [punto_corte + tramo * 0.25, punto_corte + tramo * 0.65]
    negros = 0
    validos = 0
    for t_chk in puntos:
        if t_chk >= duracion_total - 2:
            continue
        cmd = [
            "ffmpeg", "-v", "info", "-ss", f"{t_chk:.2f}", "-i", ruta_video,
            "-frames:v", "1", "-vf", "blackframe=amount=98:threshold=32", "-f", "null", "-"
        ]
        try:
            res = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=15, creationflags=subprocess_flags())
            validos += 1
            if "pblack:" in (res.stderr or ""):
                negros += 1
        except Exception:
            pass
    if validos == 0:
        return ""
    if negros == validos:
        return " | Post-audio: Pantalla en negro (Recortable)"
    return " | Post-audio: Imagen activa (Posible otro programa o pista cortada)"
def analizar_video_individual(ruta_video, tamano, paso_pct, seg_muestra, hwaccel, ignorar_micro, stop_event):
    if tamano == 0:
        return ruta_video, tamano, "CORRUPTO_VACIO", "Archivo de 0 bytes"

    try:
        with open(ruta_video, "rb") as f_bin:
            if f_bin.read(4) == b"Rar!":
                return ruta_video, tamano, "AVISO_RAR", "Archivo RAR renombrado a vídeo (extraer con WinRAR/7-Zip)"
    except Exception:
        pass

    cmd_probe = ["ffprobe", "-v", "error", "-show_entries", "format=duration:stream=codec_type,codec_name,codec_tag_string,width,height,r_frame_rate,duration:stream_tags=DURATION,language", "-of", "json", ruta_video]
    try:
        res = subprocess.run(cmd_probe, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=20, creationflags=subprocess_flags())
        if res.returncode != 0:
            err_msg = (res.stderr or "").strip().splitlines()
            return ruta_video, tamano, "CORRUPTO_CABECERA", err_msg[-1] if err_msg else "Error de cabecera ffprobe"
        info = json.loads(res.stdout or "{}")
    except Exception as e:
        return ruta_video, tamano, "ERROR_LECTURA", str(e)

    streams = info.get("streams", [])
    duracion = float(info.get("format", {}).get("duration", 0))
    tiene_video = any(s.get("codec_type") == "video" for s in streams)
    try:
        from config_db import GestorPersistencia
        v_st = [s for s in streams if s.get("codec_type") == "video"]
        a_st = [s for s in streams if s.get("codec_type") == "audio"]
        res_txt = f"{v_st[0].get('height')}p" if (v_st and v_st[0].get('height')) else ""
        langs_txt = ",".join(sorted({s.get("tags", {}).get("language", "").upper() for s in a_st if s.get("tags", {}).get("language")}))
        GestorPersistencia().guardar_metadatos_media(ruta_video, duracion, res_txt, langs_txt)
    except Exception:
        pass
    tiene_audio = any(s.get("codec_type") == "audio" for s in streams)

    if duracion <= 0 or not tiene_audio or not tiene_video:
        cmd_test = ["ffmpeg", "-v", "error", "-i", ruta_video, "-t", "2", "-f", "null", "-"]
        res_test = subprocess.run(cmd_test, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30, creationflags=subprocess_flags())
        if res_test.returncode == 0:
            return ruta_video, tamano, "OK", "Índice reconstruible (reproducible)"

    problemas = []
    for idx_s, s in enumerate(streams):
        if s.get("codec_tag_string") in ("enca", "encv") or (s.get("codec_type") == "audio" and s.get("codec_name") in ("none", "")):
            lang_e = s.get("tags", {}).get("language", f"#{idx_s}").upper()
            problemas.append(f"Pista [{lang_e}] cifrada con DRM (enca) o sin códec")

    if not tiene_video:
        problemas.append("Sin pista de vídeo")

    if duracion > 15 and tiene_audio and Path(ruta_video).suffix.lower() != ".avi":
        streams_v = [s for s in streams if s.get("codec_type") == "video"]
        audios_info = [(s.get("tags", {}).get("language", f"#{i}").upper(), obtener_duracion_stream(s)) for i, s in enumerate(streams) if s.get("codec_type") == "audio"]
        durs_validas = [d for _, d in audios_info if d > 0]
        if durs_validas:
            max_audio = max(durs_validas)
            if (duracion - max_audio) > 10:
                dur_v_real = obtener_duracion_stream(streams_v[0]) if streams_v else 0.0
                total_frames = 0
                if (dur_v_real <= 0 or abs(dur_v_real - duracion) <= 5) and streams_v:
                    dur_v_real, total_frames = obtener_duracion_real_frames(ruta_video, streams_v[0].get("r_frame_rate", "25/1"))

                if dur_v_real > 10 and abs(dur_v_real - max_audio) <= 12 and (duracion - dur_v_real) > 10:
                    extra_fr = f" [{total_frames} frames]" if total_frames > 0 else ""
                    problemas.append(f"Contenedor más largo que vídeo y audio (Vídeo/Audio: {fmt_hms(dur_v_real)}{extra_fr} vs Contenedor: {fmt_hms(duracion)} -> Recortable)")
                    duracion = dur_v_real
                else:
                    cmd_fin = ["ffmpeg", "-v", "error", "-ss", str(max_audio + 5), "-i", ruta_video, "-t", "2", "-f", "null", "-"]
                    res_fin = subprocess.run(cmd_fin, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=20, creationflags=subprocess_flags())
                    if res_fin.returncode != 0 or (res_fin.stderr or "").strip():
                        problemas.append(f"Vídeo truncado/corrupto al final (corte en {fmt_hms(max_audio)} vs cabecera {fmt_hms(duracion)})")
                    else:
                        info_post = analizar_contenido_post_audio(ruta_video, max_audio, duracion)
                        for lang, dur_a in audios_info:
                            if dur_a > 0 and (duracion - dur_a) > 10:
                                pct_f = ((duracion - dur_a) / duracion) * 100.0
                                problemas.append(f"Audio [{lang}] incompleto (-{pct_f:.1f}%, {fmt_hms(dur_a)} vs vídeo {fmt_hms(duracion)}{info_post})")
            else:
                for lang, dur_a in audios_info:
                    if dur_a > 0 and (duracion - dur_a) > 10:
                        pct_f = ((duracion - dur_a) / duracion) * 100.0
                        problemas.append(f"Audio [{lang}] incompleto (-{pct_f:.1f}%, {fmt_hms(dur_a)} vs vídeo {fmt_hms(duracion)})")

    if not tiene_audio:
        problemas.append("Sin pista de audio")
    if duracion <= 0:
        problemas.append("Duración inválida (0s)")
        return ruta_video, tamano, "ERROR_DURACION", " | ".join(problemas)
    ignorados = FALSOS_POSITIVOS + (MICRO_ERRORES_AUDIO if ignorar_micro else ())

    es_turbo = (str(paso_pct).lower() in ("fast", "turbo") or paso_pct == -1)
    if (es_turbo or paso_pct > 0) and tiene_video:
        if es_turbo:
            puntos = [0, 98]
        elif paso_pct >= 100:
            puntos = [0]
        else:
            puntos = list(range(0, 100, paso_pct)) + [98]
        for pct in puntos:
            if stop_event.is_set():
                return None
            inicio_seg = 0 if (not es_turbo and paso_pct >= 100) else (duracion * pct) / 100.0
            if inicio_seg >= duracion:
                continue

            cmd_ff = ["ffmpeg", "-v", "error"]
            if hwaccel:
                cmd_ff.extend(["-hwaccel", hwaccel])
            if es_turbo or paso_pct < 100:
                cmd_ff.extend(["-ss", f"{inicio_seg:.2f}", "-t", str(seg_muestra)])
            cmd_ff.extend(["-i", ruta_video, "-f", "null", "-"])

            try:
                res_ff = subprocess.run(cmd_ff, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=180 if (not es_turbo and paso_pct >= 100) else 45, creationflags=subprocess_flags())
                if hwaccel and (res_ff.returncode != 0 or any(x in (res_ff.stderr or "").lower() for x in ("cuda", "hwaccel", "nvdec", "hardware accelerator"))):
                    cmd_cpu = [x for x in cmd_ff if x not in ("-hwaccel", hwaccel)]
                    res_ff = subprocess.run(cmd_cpu, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=180 if (not es_turbo and paso_pct >= 100) else 45, creationflags=subprocess_flags())

                lineas_reales = [l for l in (res_ff.stderr or "").splitlines() if l.strip() and not any(fp in l for fp in ignorados)]
                if lineas_reales and inicio_seg > 10 and any(k in lineas_reales[0].lower() for k in ("top block unavailable", "gray chroma", "concealing", "error while decoding mb", "cabac")):
                    cmd_recheck = ["ffmpeg", "-v", "fatal", "-ss", f"{max(0, inicio_seg - 25):.2f}", "-i", ruta_video, "-t", str(seg_muestra + 25), "-map", "0:v:0", "-f", "null", "-"]
                    res_rc = subprocess.run(cmd_recheck, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120, creationflags=subprocess_flags())
                    lineas_reales = [l for l in (res_rc.stderr or "").splitlines() if l.strip() and not any(fp in l for fp in ignorados)]

                if lineas_reales:
                    err_linea = lineas_reales[0] if lineas_reales else "Error de decodificación FFmpeg"
                    etiqueta_extra = ""
                    if pct == 98 and tiene_audio and duracion > 60:
                        durs_a_chk = [obtener_duracion_stream(s) for s in streams if s.get("codec_type") == "audio" and obtener_duracion_stream(s) > 0]
                        if durs_a_chk and 10 <= (duracion - min(durs_a_chk)) <= 480:
                            fin_m, fin_s = divmod(int(min(durs_a_chk)), 60)
                            etiqueta_extra = f" [Metraje sobrante tras fin audio en {fin_m}:{fin_s:02d} -> Recortable]"
                    problemas.append(f"[{pct}% min {int(inicio_seg // 60)}]{etiqueta_extra} {err_linea[:260]}")
                    break
            except subprocess.TimeoutExpired:
                problemas.append(f"[{pct}%] Timeout decodificando")
                break
            except Exception as e:
                problemas.append(f"[{pct}%] {e}")
                break

    if not es_turbo and paso_pct > 0 and tiene_video and Path(ruta_video).suffix.lower() != ".avi" and not stop_event.is_set():
        saltos = detectar_saltos_tiempo(ruta_video, umbral_seg=20.0)
        for t_ini, t_fin, diff in saltos[:3]:
            problemas.append(f"Salto temporal ({int(t_ini//60)}:{int(t_ini%60):02d} -> {int(t_fin//60)}:{int(t_fin%60):02d}, -{int(diff)}s)")
        if len(saltos) > 3:
            problemas.append(f"(+{len(saltos)-3} saltos más)")

        if tiene_audio:
            for t_ini, t_fin, _ in detectar_saltos_audio(ruta_video, umbral_seg=15.0)[:2]:
                problemas.append(f"Salto/desfase audio ({int(t_ini//60)}:{int(t_ini%60):02d} -> {int(t_fin//60)}:{int(t_fin%60):02d})")

    if problemas:
        return ruta_video, tamano, "CON_ERRORES", " | ".join(problemas)
    return ruta_video, tamano, "OK", "Verificado correctamente"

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
        for pct_chk in (0.75, 0.85, 0.92, 0.96):
            t_chk = fin_real_v * pct_chk
            cmd_b = ["ffmpeg", "-v", "info", "-ss", f"{t_chk:.2f}", "-i", ruta_video, "-frames:v", "1", "-vf", "blackframe=amount=98:threshold=32", "-f", "null", "-"]
            try:
                rb = subprocess.run(cmd_b, capture_output=True, text=True, timeout=8, creationflags=subprocess_flags())
                if "pblack:" in (rb.stderr or ""):
                    corte_negro = min(corte_negro, t_chk)
                    break
            except Exception:
                pass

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
