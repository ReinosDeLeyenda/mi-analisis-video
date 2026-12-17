import json
import math
import struct
import subprocess
from motor_ffmpeg import (
    obtener_duracion_real_audio,
    obtener_duracion_stream,
    subprocess_flags,
)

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

def comparar_voces_dos_videos(ruta1, ruta2, pct_video=20):
    import concurrent.futures
    pct = max(10, min(100, int(pct_video or 20)))

    def _info_pistas(r):
        rp = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration:stream=index,codec_type,codec_name,channels:stream_tags=language,title,DURATION", "-of", "json", r],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=20, creationflags=subprocess_flags()
        )
        d = json.loads(rp.stdout or "{}")
        dur_f = float(d.get("format", {}).get("duration", 0) or 0)
        auds = [s for s in d.get("streams", []) if s.get("codec_type") == "audio"]
        return dur_f, auds

    dur1, auds1 = _info_pistas(ruta1)
    dur2, auds2 = _info_pistas(ruta2)
    if not auds1 or not auds2:
        return []

    dur_comun = min(dur1, dur2)
    margen_desfase = 15.0
    seg_muestra = 25.0
    if dur_comun <= 35.0:
        seg_muestra = max(5.0, dur_comun * 0.8)
        puntos = [0.0]
    elif pct >= 100:
        n_muestras = max(1, int(dur_comun // seg_muestra))
        puntos = [k * seg_muestra for k in range(n_muestras)]
    else:
        tiempo_obj = dur_comun * (pct / 100.0)
        n_muestras = max(2, int(round(tiempo_obj / seg_muestra)))
        paso = (dur_comun - seg_muestra) / float(n_muestras + 1)
        puntos = [paso * (k + 1) for k in range(n_muestras)]

    def _extraer_env(ruta, idx_a, t_ini, dur_ext):
        cmd = [
            "ffmpeg", "-v", "error", "-ss", f"{max(0.0, t_ini):.2f}", "-t", f"{dur_ext:.2f}",
            "-i", ruta, "-map", f"0:a:{idx_a}",
            "-af", "highpass=f=300,lowpass=f=3400",
            "-ac", "1", "-ar", "8000", "-f", "s16le", "-"
        ]
        try:
            rf = subprocess.run(cmd, capture_output=True, timeout=25, creationflags=subprocess_flags())
            if rf.returncode == 0 and len(rf.stdout) >= 1600:
                n = len(rf.stdout) // 2
                m = struct.unpack(f"<{n}h", rf.stdout[:n * 2])
                # Bloques de 100 ms (800 muestras a 8000 Hz)
                return [math.sqrt(sum(x * x for x in m[i:i + 800]) / 800.0) for i in range(0, n - 800, 800)]
        except Exception:
            pass
        return []

    def _mejor_corr_deslizada(a, b):
        na, nb = len(a), len(b)
        if na < 25 or nb < na:
            return None
        ma = sum(a) / na
        da = [x - ma for x in a]
        den_a = math.sqrt(sum(x * x for x in da))
        # Si el fragmento es silencio plano, descartarlo
        if den_a < 50.0:
            return None

        mejor = -1.0
        max_shift = nb - na
        for shift in range(0, max_shift + 1):
            sub_b = b[shift:shift + na]
            mb = sum(sub_b) / na
            num = 0.0
            sum_sq_b = 0.0
            for xa, xb in zip(da, sub_b):
                db_val = xb - mb
                num += xa * db_val
                sum_sq_b += db_val * db_val
            den_b = math.sqrt(sum_sq_b)
            if den_b > 0:
                r = num / (den_a * den_b)
                if r > mejor:
                    mejor = r
        return max(0.0, min(100.0, mejor * 100.0)) if mejor >= 0 else None

    # Extraer todas las muestras en paralelo (V1 exacto, V2 con margen +-15s para absorber desfases/intros)
    tareas = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as ex:
        for i in range(len(auds1)):
            for k, t0 in enumerate(puntos):
                tareas[("v1", i, k)] = ex.submit(_extraer_env, ruta1, i, t0, seg_muestra)
        for j in range(len(auds2)):
            for k, t0 in enumerate(puntos):
                t_ini_2 = max(0.0, t0 - margen_desfase)
                dur_ext_2 = seg_muestra + (t0 - t_ini_2) + margen_desfase
                tareas[("v2", j, k)] = ex.submit(_extraer_env, ruta2, j, t_ini_2, dur_ext_2)

    datos_env = {clave: fut.result() for clave, fut in tareas.items()}

    resultados = []
    for i, a1 in enumerate(auds1):
        l1 = a1.get("tags", {}).get("language", "und").upper()
        for j, a2 in enumerate(auds2):
            l2 = a2.get("tags", {}).get("language", "und").upper()
            sims = []
            for k in range(len(puntos)):
                s_val = _mejor_corr_deslizada(datos_env[("v1", i, k)], datos_env[("v2", j, k)])
                if s_val is not None:
                    sims.append(s_val)
            if sims:
                # Promediar el 75% superior de muestras válidas para ignorar cortes puntuales de escenas
                sims.sort(reverse=True)
                top_n = max(1, int(len(sims) * 0.75))
                sim = sum(sims[:top_n]) / top_n
            else:
                sim = 0.0
            estado = "Mismo idioma" if sim >= 82.0 else ("Posible mismo idioma (distinto montaje)" if sim >= 74.0 else "Idioma distinto")
            resultados.append((i, l1, j, l2, sim, estado))
    return resultados
