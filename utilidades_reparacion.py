import json
import os
import subprocess
import time
from motor_ffmpeg import subprocess_flags

def _validar_y_reemplazar_con_bak(ruta_original, ruta_temp, dur_esperada=0.0):
    if not os.path.exists(ruta_temp) or os.path.getsize(ruta_temp) < 10240:
        return False, "El archivo generado no existe o está vacío."
    tam_orig = os.path.getsize(ruta_original) if os.path.exists(ruta_original) else 0
    tam_temp = os.path.getsize(ruta_temp)
    if tam_orig > 0 and tam_temp < (tam_orig * 0.25):
        return False, f"El archivo resultante es demasiado pequeño ({tam_temp} bytes vs {tam_orig} bytes)."

    res = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration:stream=codec_type", "-of", "json", ruta_temp],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=20, creationflags=subprocess_flags()
    )
    if res.returncode != 0:
        return False, "ffprobe no pudo validar la cabecera del archivo generado."
    try:
        info = json.loads(res.stdout or "{}")
        dur_nueva = float(info.get("format", {}).get("duration", 0))
        streams = info.get("streams", [])
        tiene_v = any(s.get("codec_type") == "video" for s in streams)
        if not tiene_v or dur_nueva <= 1.0:
            return False, "El archivo generado carece de pista de vídeo o duración válida."
        if dur_esperada > 15:
            if dur_nueva < (dur_esperada - 5.0):
                return False, f"El archivo está incompleto / truncado (duración resultante {dur_nueva:.1f}s frente a {dur_esperada:.1f}s esperados)."
            if dur_nueva > (dur_esperada + 5.0):
                return False, f"Duración resultante ({dur_nueva:.1f}s) mayor a la esperada ({dur_esperada:.1f}s)."
    except Exception as ex:
        return False, f"Error validando integridad: {ex}"

    ruta_bak = ruta_original + ".bak"
    if os.path.exists(ruta_bak):
        idx_bak = 1
        while os.path.exists(f"{ruta_original}.{idx_bak}.bak"):
            idx_bak += 1
        ruta_bak = f"{ruta_original}.{idx_bak}.bak"

    os.rename(ruta_original, ruta_bak)
    base_no_ext = os.path.splitext(ruta_original)[0]
    destino = base_no_ext + ".mkv" if ruta_temp.lower().endswith(".mkv") else ruta_original
    if os.path.exists(destino):
        candidato = f"{base_no_ext}_reparado.mkv"
        contador = 1
        while os.path.exists(candidato):
            candidato = f"{base_no_ext}_reparado_{contador}.mkv"
            contador += 1
        destino = candidato
    os.rename(ruta_temp, destino)
    return True, destino


def verificar_negro_desde(ruta_video, seg_corte, dur_total):
    tramo = dur_total - seg_corte
    if tramo < 5:
        return True, ""
    puntos = [seg_corte + tramo * 0.15, seg_corte + tramo * 0.50, seg_corte + tramo * 0.85]
    negros, validos = 0, 0
    for t_chk in puntos:
        if t_chk >= dur_total - 1:
            continue
        cmd = ["ffmpeg", "-v", "info", "-ss", f"{t_chk:.2f}", "-i", ruta_video, "-frames:v", "1", "-vf", "blackframe=amount=98:threshold=32", "-f", "null", "-"]
        try:
            res = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=12, creationflags=subprocess_flags())
            validos += 1
            if "pblack:" in (res.stderr or ""):
                negros += 1
        except Exception:
            pass
    m_c, s_c = divmod(int(seg_corte), 60)
    if validos > 0 and negros == validos:
        return True, f"\n\n✅ A partir de {m_c}:{s_c:02d} todo está en negro."
    return False, f"\n\n🛑 ¡PELIGRO! Después de {m_c}:{s_c:02d} HAY IMAGEN ACTIVA (no está en negro).\nSi recortas perderás contenido del episodio (usa 'Pegar audio' si tienes otra pista completa)."
