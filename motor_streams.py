import json
import re
import subprocess
from motor_ffmpeg import subprocess_flags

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

def analizar_postcreditos_detallado(ruta_video):
    rp = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration:stream=codec_type,duration:stream_tags=DURATION", "-of", "json", ruta_video],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=20, creationflags=subprocess_flags()
    )
    datos = json.loads(rp.stdout or "{}")
    dur_vid = float(datos.get("format", {}).get("duration", 0) or 0)
    audios = [s for s in datos.get("streams", []) if s.get("codec_type") == "audio"]
    durs_a = [obtener_duracion_stream(a) for a in audios if obtener_duracion_stream(a) > 0]
    if not durs_a or dur_vid <= 0:
        return None

    fin_audio = min(durs_a)
    if (dur_vid - fin_audio) <= 3.0:
        return {
            "tiene_tramo": False,
            "fin_audio": fin_audio,
            "dur_vid": dur_vid,
            "resumen": "Sin tramo post-audio significativo (audio y vídeo acaban a la vez)."
        }

    tramo_tot = dur_vid - fin_audio
    # Ejecutar blackdetect sobre todo el tramo desde fin_audio hasta el final
    cmd = [
        "ffmpeg", "-v", "info", "-ss", f"{fin_audio:.2f}", "-i", ruta_video,
        "-vf", "scale=320:-2,blackdetect=d=1.0:pic_th=0.90:pix_th=0.15",
        "-an", "-f", "null", "-"
    ]
    res = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=600, creationflags=subprocess_flags())
    err = res.stderr or ""

    tramos_negro = []
    for m in re.finditer(r"black_start:([\d\.]+)\s+black_end:([\d\.]+)\s+black_duration:([\d\.]+)", err):
        b_ini = fin_audio + float(m.group(1))
        b_fin = fin_audio + float(m.group(2))
        b_dur = float(m.group(3))
        if b_dur >= 1.0:
            tramos_negro.append((b_ini, min(dur_vid, b_fin), b_dur))

    seg_negro_tot = sum(t[2] for t in tramos_negro)
    pct_negro = min(100.0, max(0.0, (seg_negro_tot / tramo_tot) * 100.0))

    def _mmss(s):
        m, sg = divmod(int(s), 60)
        return f"{m}:{sg:02d}"

    tramos_txt = [f"{_mmss(ini)}-{_mmss(fin)} ({int(round(d))}s)" for ini, fin, d in tramos_negro]
    empieza_en_negro = bool(tramos_negro and tramos_negro[0][0] <= (fin_audio + 3.0) and tramos_negro[0][2] >= 10.0)

    if pct_negro >= 90.0:
        diag = f"Post-audio: {pct_negro:.0f}% negro ({int(round(seg_negro_tot))}s/{int(round(tramo_tot))}s) -> Negro completo (Recortable)"
    elif empieza_en_negro:
        diag = f"Post-audio: {pct_negro:.0f}% negro | Tramos negro: {', '.join(tramos_txt[:4])} -> Negro tras créditos + imagen tardía/bugeada (Recortable)"
    elif tramos_negro:
        diag = f"Post-audio: {pct_negro:.0f}% negro | Tramos negro: {', '.join(tramos_txt[:4])} -> Imagen activa con pausas en negro"
    else:
        diag = f"Post-audio: 0% negro ({int(round(tramo_tot))}s de imagen activa continua -> Posible pista cortada)"

    return {
        "tiene_tramo": True,
        "fin_audio": fin_audio,
        "dur_vid": dur_vid,
        "tramo_tot": tramo_tot,
        "seg_negro_tot": seg_negro_tot,
        "pct_negro": pct_negro,
        "tramos_negro": tramos_negro,
        "tramos_txt": tramos_txt,
        "diag": diag,
    }
