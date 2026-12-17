import json
import os
import re
import subprocess
import tempfile
from pathlib import Path
from config_db import FALSOS_POSITIVOS, MICRO_ERRORES_AUDIO, fmt_hms

def subprocess_flags():
    return subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0


from motor_streams import (
    analizar_contenido_post_audio,
    obtener_duracion_real_audio,
    obtener_duracion_real_frames,
    obtener_duracion_stream,
)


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

    if (duracion <= 0 or not tiene_video) and tiene_audio:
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


from motor_audio import analizar_mejor_pista_donante, analizar_pistas_duplicadas_vocal, comparar_voces_dos_videos
from motor_streams import analizar_postcreditos_detallado, detectar_saltos_audio, detectar_saltos_tiempo
from motor_ondas import generar_mapa_video, preparar_datos_ondas
