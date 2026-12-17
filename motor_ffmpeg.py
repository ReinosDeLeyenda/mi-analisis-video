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

def obtener_duracion_real_audio(ruta_video, audio_idx, dur_tag, dur_video):
    # Comprobar si existen paquetes de audio reales más allá del Tag DURATION
    if dur_tag <= 0 or (dur_video - dur_tag) <= 10:
        return dur_tag
    t_test = min(dur_video - 3.0, dur_tag + (dur_video - dur_tag) * 0.85)
    if t_test <= dur_tag + 2.0:
        return dur_tag
    cmd = ["ffmpeg", "-v", "error", "-ss", f"{t_test:.2f}", "-i", ruta_video, "-map", f"0:a:{audio_idx}", "-t", "1.5", "-f", "null", "-"]
    try:
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=12, creationflags=subprocess_flags())
        # Si ffmpeg decodifica sin error y no sale vacío, la pista de audio sigue viva hasta el final
        if res.returncode == 0 and not (res.stderr or "").strip():
            # Verificar con ffprobe si realmente leyó paquetes en ese tramo
            cmd_p = ["ffprobe", "-v", "error", "-read_intervals", f"{t_test:.1f}%+2", "-select_streams", f"a:{audio_idx}", "-show_entries", "packet=pts_time", "-of", "default=noprint_wrappers=1:nokey=1", ruta_video]
            rp = subprocess.run(cmd_p, capture_output=True, text=True, timeout=12, creationflags=subprocess_flags())
            pts = [float(x) for x in (rp.stdout or "").splitlines() if x.strip()]
            if pts and max(pts) > dur_tag + 5.0:
                return dur_video
    except Exception:
        pass
    return dur_tag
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
    if tramo < 8:
        return ""
    t_vacio = min(duracion_total - 1.0, punto_corte + 5.0)
    if t_vacio > punto_corte:
        cmd_v = ["ffmpeg", "-v", "info", "-ss", f"{t_vacio:.2f}", "-i", ruta_video, "-t", "2", "-f", "null", "-"]
        try:
            rv = subprocess.run(cmd_v, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=12, creationflags=subprocess_flags())
            err_v = rv.stderr or ""
            if "Output file is empty" in err_v or re.search(r"frame=\s*0\b", err_v):
                return " | Post-audio: Sin fotogramas reales (Contenedor inflado -> Recortable)"
        except Exception:
            pass

    # Muestrear 5 puntos (10%, 25%, 45%, 65%, 85%) para distinguir negro puro, créditos o transición negra + otro programa
    porcentajes = (0.10, 0.25, 0.45, 0.65, 0.85)
    estados = []  # "N" = negro puro, "C" = créditos, "A" = escena activa

    for p_rel in porcentajes:
        t_chk = punto_corte + tramo * p_rel
        if t_chk >= duracion_total - 1.5:
            continue
        cmd = [
            "ffmpeg", "-v", "info", "-ss", f"{t_chk:.2f}", "-i", ruta_video,
            "-frames:v", "1", "-vf", "signalstats,metadata=mode=print",
            "-f", "null", "-"
        ]
        try:
            res = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=15, creationflags=subprocess_flags())
            out = res.stderr or ""
            m_avg = re.search(r"lavfi\.signalstats\.YAVG=([\d\.]+)", out)
            m_max = re.search(r"lavfi\.signalstats\.YMAX=([\d\.]+)", out)
            m_sat = re.search(r"lavfi\.signalstats\.SATAVG=([\d\.]+)", out)
            if m_avg and m_max:
                yavg = float(m_avg.group(1))
                ymax = float(m_max.group(1))
                satavg = float(m_sat.group(1)) if m_sat else 50.0
                if yavg <= 20.0 and ymax <= 35.0:
                    estados.append("N")
                elif (yavg <= 65.0 and ymax >= 155.0) or (yavg <= 75.0 and satavg <= 18.0 and ymax >= 150.0):
                    estados.append("C")
                else:
                    estados.append("A")
        except Exception:
            pass

    if not estados:
        return ""
    negros_puros = estados.count("N")
    creditos = estados.count("C")
    escena_activa = estados.count("A")

    if negros_puros == len(estados):
        return " | Post-audio: Pantalla en negro (Recortable)"
    # Si empieza en negro tras el corte (10% o 25%) y luego hay imagen activa (otro programa/episodio pegado)
    if estados[0] == "N" and escena_activa >= 1:
        return " | Post-audio: Negro + inicio de otro programa (Recortable)"
    if creditos >= 1 and creditos >= escena_activa:
        return " | Post-audio: Créditos finales (Sugerido: Pegar audio)"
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
        try:
            res_test = subprocess.run(cmd_test, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30, creationflags=subprocess_flags())
            if res_test.returncode == 0:
                return ruta_video, tamano, "OK", "Índice reconstruible (reproducible)"
        except subprocess.TimeoutExpired:
            return ruta_video, tamano, "TIMEOUT_ESCANEO", "Timeout comprobando cabecera/índice inválido"

    problemas = []
    for idx_s, s in enumerate(streams):
        if s.get("codec_tag_string") in ("enca", "encv") or (s.get("codec_type") == "audio" and s.get("codec_name") in ("none", "")):
            lang_e = s.get("tags", {}).get("language", f"#{idx_s}").upper()
            problemas.append(f"Pista [{lang_e}] cifrada con DRM (enca) o sin códec")

    if not tiene_video:
        problemas.append("Sin pista de vídeo")

    if duracion > 15 and tiene_audio and Path(ruta_video).suffix.lower() != ".avi":
        streams_v = [s for s in streams if s.get("codec_type") == "video"]
        audios_info = [(s.get("tags", {}).get("language", f"#{idx_a + 1}").upper(), obtener_duracion_real_audio(ruta_video, idx_a, obtener_duracion_stream(s), duracion)) for idx_a, s in enumerate([st for st in streams if st.get("codec_type") == "audio"])]
        durs_validas = [d for _, d in audios_info if d > 0]
        if durs_validas:
            max_audio = max(durs_validas)
            min_audio_ok = min(durs_validas)
            dur_v_real = obtener_duracion_stream(streams_v[0]) if streams_v else 0.0
            total_frames = 0
            if (duracion - min_audio_ok) > 10 and (dur_v_real <= 0 or abs(dur_v_real - duracion) <= 5) and streams_v:
                dur_v_real, total_frames = obtener_duracion_real_frames(ruta_video, streams_v[0].get("r_frame_rate", "25/1"))

            if dur_v_real > 10 and (duracion - dur_v_real) > 10 and (abs(dur_v_real - max_audio) <= 15 or abs(dur_v_real - min_audio_ok) <= 15):
                # Verificar con ffmpeg que realmente no existen fotogramas tras dur_v_real (evita falsos positivos en VFR / r_frame_rate doble)
                cmd_vfr = ["ffmpeg", "-v", "info", "-ss", f"{dur_v_real + 8.0:.2f}", "-i", ruta_video, "-t", "2", "-f", "null", "-"]
                try:
                    res_vfr = subprocess.run(cmd_vfr, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=15, creationflags=subprocess_flags())
                    err_vfr = res_vfr.stderr or ""
                    if "Output file is empty" not in err_vfr and not re.search(r"frame=\s*0\b", err_vfr):
                        dur_v_real = duracion
                except subprocess.TimeoutExpired:
                    pass
            if dur_v_real > 10 and (duracion - dur_v_real) > 10 and (abs(dur_v_real - max_audio) <= 15 or abs(dur_v_real - min_audio_ok) <= 15):
                extra_fr = f" [{total_frames} frames]" if total_frames > 0 else ""
                pct_perdido = ((duracion - dur_v_real) / duracion) * 100.0
                if pct_perdido >= 25.0:
                    problemas.append(f"Vídeo truncado / incompleto (-{pct_perdido:.1f}%, corte real en {fmt_hms(dur_v_real)}{extra_fr} vs cabecera {fmt_hms(duracion)} -> Buscar otra fuente)")
                else:
                    problemas.append(f"Contenedor más largo que vídeo y audio (Vídeo/Audio: {fmt_hms(dur_v_real)}{extra_fr} vs Contenedor: {fmt_hms(duracion)} -> Recortable)")
                duracion = dur_v_real
            elif (duracion - max_audio) > 10:
                cmd_fin = ["ffmpeg", "-v", "error", "-ss", str(max_audio + 5), "-i", ruta_video, "-t", "2", "-f", "null", "-"]
                try:
                    res_fin = subprocess.run(cmd_fin, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=20, creationflags=subprocess_flags())
                    if res_fin.returncode != 0 or (res_fin.stderr or "").strip():
                        problemas.append(f"Vídeo truncado/corrupto al final (corte en {fmt_hms(max_audio)} vs cabecera {fmt_hms(duracion)})")
                    else:
                        info_post = analizar_contenido_post_audio(ruta_video, max_audio, duracion)
                        for lang, dur_a in audios_info:
                            if dur_a > 0 and (duracion - dur_a) > 10:
                                pct_f = ((duracion - dur_a) / duracion) * 100.0
                                problemas.append(f"Audio [{lang}] incompleto (-{pct_f:.1f}%, {fmt_hms(dur_a)} vs vídeo {fmt_hms(duracion)}{info_post})")
                except subprocess.TimeoutExpired:
                    problemas.append(f"Timeout comprobando tramo final tras {fmt_hms(max_audio)}")
            else:
                for lang, dur_a in audios_info:
                    if dur_a > 0 and (duracion - dur_a) > 10:
                        pct_f = ((duracion - dur_a) / duracion) * 100.0
                        info_c = analizar_contenido_post_audio(ruta_video, dur_a, duracion) if (duracion - dur_a) >= 20 else ""
                        problemas.append(f"Audio [{lang}] incompleto (-{pct_f:.1f}%, {fmt_hms(dur_a)} vs vídeo {fmt_hms(duracion)}{info_c})")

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
                if not lineas_reales and res_ff.returncode != 0:
                    lineas_reales = [f"Error de decodificación FFmpeg (código {res_ff.returncode})"]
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

def analizar_pistas_duplicadas_vocal(ruta_video, num_muestras=5):
    import math, struct
    rp = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration:stream=index,codec_name,channels:stream_tags=language,title,DURATION", "-select_streams", "a", "-of", "json", ruta_video],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=20, creationflags=subprocess_flags()
    )
    info = json.loads(rp.stdout or "{}")
    dur_tot = float(info.get("format", {}).get("duration", 0))
    streams = info.get("streams", [])
    if len(streams) < 2 or dur_tot <= 30:
        return {"pistas": [], "comparativas": [], "candidatas_borrar": []}

    pistas_meta = []
    for idx, s in enumerate(streams):
        tags = s.get("tags", {})
        dur_s = obtener_duracion_real_audio(ruta_video, idx, obtener_duracion_stream(s), dur_tot)
        pistas_meta.append({
            "idx": idx,
            "codec": s.get("codec_name", ""),
            "ch": s.get("channels", 0),
            "lang": tags.get("language", "N/A"),
            "title": tags.get("title", ""),
            "dur": dur_s
        })

    n_m = max(2, min(15, int(num_muestras or 5)))
    dur_min_valida = min([p["dur"] for p in pistas_meta if p["dur"] > 30] or [dur_tot])
    limite_t = max(35.0, dur_min_valida - 15.0)
    paso = limite_t / (n_m + 1)
    puntos = [paso * (k + 1) for k in range(n_m)]

    def _huella(idx_a):
        bloques = []
        for t_ini in puntos:
            cmd = [
                "ffmpeg", "-v", "error", "-ss", f"{t_ini:.1f}", "-t", "20", "-i", ruta_video,
                "-map", f"0:a:{idx_a}", "-af", "highpass=f=300,lowpass=f=3400",
                "-ac", "1", "-ar", "8000", "-f", "s16le", "-"
            ]
            try:
                res = subprocess.run(cmd, capture_output=True, timeout=15, creationflags=subprocess_flags())
                if res.returncode == 0 and len(res.stdout) >= 200:
                    n = len(res.stdout) // 2
                    m = struct.unpack(f"<{n}h", res.stdout[:n*2])
                    bloques.extend([math.sqrt(sum(x*x for x in m[i:i+400]) / 400.0) for i in range(0, n - 400, 400)])
            except Exception:
                pass
        return bloques

    def _corr(a, b):
        n = min(len(a), len(b))
        if n < 30:
            return 0.0
        a, b = a[:n], b[:n]
        ma, mb = sum(a)/n, sum(b)/n
        num = sum((x - ma)*(y - mb) for x, y in zip(a, b))
        den = math.sqrt(sum((x - ma)**2 for x in a) * sum((y - mb)**2 for y in b))
        return (num / den * 100.0) if den > 0 else 0.0

    huellas = [_huella(i) for i in range(len(streams))]
    comparativas = []
    candidatas = set()

    for i in range(len(streams)):
        for j in range(i + 1, len(streams)):
            sim = _corr(huellas[i], huellas[j])
            comparativas.append((i, j, sim))
            if sim >= 85.0:
                di, dj = pistas_meta[i]["dur"], pistas_meta[j]["dur"]
                if di > 0 and dj > 0:
                    if (di - dj) > 15:
                        candidatas.add((j, i, sim))
                    elif (dj - di) > 15:
                        candidatas.add((i, j, sim))

    return {"pistas": pistas_meta, "comparativas": comparativas, "candidatas_borrar": sorted(candidatas)}
def analizar_mejor_pista_donante(ruta_video, idx_corta, indices_candidatas, t_corte, dur_total):
    import math, struct
    rp = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "a", "-show_entries", "stream=index,codec_name,channels:stream_tags=language,title", "-of", "json", ruta_video],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=15, creationflags=subprocess_flags()
    )
    streams = json.loads(rp.stdout or "{}").get("streams", [])
    if idx_corta >= len(streams) or not indices_candidatas:
        return indices_candidatas[0] if indices_candidatas else 0, [], ""

    st_corta = streams[idx_corta]
    codec_corta = st_corta.get("codec_name", "").lower()
    ch_corta = int(st_corta.get("channels", 0) or 0)

    def _puntuar_codec(st):
        pts = 0
        if st.get("codec_name", "").lower() == codec_corta:
            pts += 50
        if int(st.get("channels", 0) or 0) == ch_corta:
            pts += 30
        return pts

    if len(indices_candidatas) == 1:
        idx_u = indices_candidatas[0]
        s_u = streams[idx_u]
        info_u = [{
            "idx": idx_u,
            "codec": s_u.get("codec_name", ""),
            "ch": s_u.get("channels", 0),
            "lang": s_u.get("tags", {}).get("language", "N/A"),
            "title": s_u.get("tags", {}).get("title", ""),
            "sim_voz": 0.0,
            "es_musica": False,
            "motivo": "Única pista completa disponible"
        }]
        return idx_u, info_u, "Única pista completa disponible"

    # 1. Comprobar en el tramo faltante (t_corte -> dur_total) si es solo música (baja energía vocal 300-3400Hz frente a banda completa)
    tramo_falta = max(5.0, min(60.0, dur_total - t_corte - 1.0))
    es_solo_musica = False
    idx_ref_falta = indices_candidatas[0]
    try:
        cmd_full = ["ffmpeg", "-v", "error", "-ss", f"{t_corte:.1f}", "-t", f"{tramo_falta:.1f}", "-i", ruta_video, "-map", f"0:a:{idx_ref_falta}", "-ac", "1", "-ar", "8000", "-f", "s16le", "-"]
        cmd_voz = ["ffmpeg", "-v", "error", "-ss", f"{t_corte:.1f}", "-t", f"{tramo_falta:.1f}", "-i", ruta_video, "-map", f"0:a:{idx_ref_falta}", "-af", "highpass=f=300,lowpass=f=3400", "-ac", "1", "-ar", "8000", "-f", "s16le", "-"]
        rf = subprocess.run(cmd_full, capture_output=True, timeout=15, creationflags=subprocess_flags())
        rv = subprocess.run(cmd_voz, capture_output=True, timeout=15, creationflags=subprocess_flags())
        if len(rf.stdout) > 200 and len(rv.stdout) > 200:
            nf = len(rf.stdout) // 2
            nv = len(rv.stdout) // 2
            mf = struct.unpack(f"<{nf}h", rf.stdout[:nf*2])
            mv = struct.unpack(f"<{nv}h", rv.stdout[:nv*2])
            rms_f = math.sqrt(sum(x*x for x in mf) / nf) or 1.0
            rms_v = math.sqrt(sum(x*x for x in mv) / nv)
            # Si la energía en frecuencias vocales es < 22% de la energía total, el tramo faltante es música/ambiente
            if (rms_v / rms_f) < 0.22:
                es_solo_musica = True
    except Exception:
        pass

    # 2. Extraer huella vocal en los 45s previos al corte para detectar si alguna candidata es en el mismo idioma
    t_prev = max(0.0, t_corte - 48.0)
    dur_prev = max(10.0, min(45.0, t_corte - t_prev - 1.0))

    def _huella_prev(idx_a):
        cmd = ["ffmpeg", "-v", "error", "-ss", f"{t_prev:.1f}", "-t", f"{dur_prev:.1f}", "-i", ruta_video, "-map", f"0:a:{idx_a}", "-af", "highpass=f=300,lowpass=f=3400", "-ac", "1", "-ar", "8000", "-f", "s16le", "-"]
        try:
            res = subprocess.run(cmd, capture_output=True, timeout=15, creationflags=subprocess_flags())
            if res.returncode == 0 and len(res.stdout) >= 200:
                n = len(res.stdout) // 2
                m = struct.unpack(f"<{n}h", res.stdout[:n*2])
                return [math.sqrt(sum(x*x for x in m[i:i+400]) / 400.0) for i in range(0, n - 400, 400)]
        except Exception:
            pass
        return []

    def _corr(a, b):
        n = min(len(a), len(b))
        if n < 20:
            return 0.0
        a, b = a[:n], b[:n]
        ma, mb = sum(a)/n, sum(b)/n
        num = sum((x - ma)*(y - mb) for x, y in zip(a, b))
        den = math.sqrt(sum((x - ma)**2 for x in a) * sum((y - mb)**2 for y in b))
        return (num / den * 100.0) if den > 0 else 0.0

    h_corta = _huella_prev(idx_corta) if not es_solo_musica else []
    detalles = []
    mejor_idx = indices_candidatas[0]
    mejor_score = -1

    for idx_c in indices_candidatas:
        st = streams[idx_c]
        sim = _corr(h_corta, _huella_prev(idx_c)) if h_corta else 0.0
        score_codec = _puntuar_codec(st)

        if es_solo_musica:
            score_total = score_codec
            motivo = f"Tramo faltante es música/ambiente -> Afinidad de códec ({st.get('codec_name')} {st.get('channels')}ch)"
        elif sim >= 85.0:
            score_total = 1000 + sim + score_codec
            motivo = f"Mismo idioma detectado por voz ({sim:.1f}% similitud)"
        else:
            score_total = score_codec
            motivo = f"Otro idioma ({sim:.1f}% voz) -> Afinidad de códec ({st.get('codec_name')} {st.get('channels')}ch)"

        detalles.append({
            "idx": idx_c,
            "codec": st.get("codec_name", ""),
            "ch": st.get("channels", 0),
            "lang": st.get("tags", {}).get("language", "N/A"),
            "title": st.get("tags", {}).get("title", ""),
            "sim_voz": sim,
            "es_musica": es_solo_musica,
            "motivo": motivo
        })
        if score_total > mejor_score:
            mejor_score = score_total
            mejor_idx = idx_c

    motivo_ganador = next((d["motivo"] for d in detalles if d["idx"] == mejor_idx), "")
    return mejor_idx, detalles, motivo_ganador