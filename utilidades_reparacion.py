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
    tramo = max(1.0, dur_total - seg_corte)
    m_c, s_c = divmod(int(seg_corte), 60)

    def _es_frame_negro(t_pos):
        cmd = [
            "ffmpeg", "-v", "info", "-ss", f"{t_pos:.2f}", "-i", ruta_video,
            "-frames:v", "1", "-vf", "blackdetect=d=0.01:pic_th=0.90:pix_th=0.15",
            "-f", "null", "-"
        ]
        try:
            res = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=10, creationflags=subprocess_flags())
            err = res.stderr or ""
            if "Output file is empty" in err or "frame=    0" in err or "frame=0" in err:
                return True
            return "black_start" in err
        except Exception:
            return None

    # 1. Comprobar primero el tramo inmediato tras el fin del audio (0s a +35s) para detectar negro post-créditos
    offsets_inmediatos = [off for off in (1.5, 6.0, 12.0, 20.0, 30.0) if (seg_corte + off) < (dur_total - 0.5)]
    negros_seguidos_inicio = 0
    dur_negro_inicial = 0.0
    for off in offsets_inmediatos:
        st = _es_frame_negro(seg_corte + off)
        if st is True:
            negros_seguidos_inicio += 1
            dur_negro_inicial = off
        elif st is False:
            break

    # 2. Comprobar 6 puntos repartidos por todo el tramo sobrante
    puntos = [seg_corte + tramo * f for f in (0.05, 0.22, 0.40, 0.60, 0.80, 0.95) if (seg_corte + tramo * f) < (dur_total - 0.5)]
    if not puntos:
        puntos = [max(0.0, dur_total - 1.0)]

    negros, validos = 0, 0
    for t_pos in puntos:
        st = _es_frame_negro(t_pos)
        if st is not None:
            validos += 1
            if st is True:
                negros += 1

    if validos > 0 and negros == validos:
        return True, f"\n\n✅ A partir de {m_c}:{s_c:02d} todo está en negro."

    if dur_negro_inicial >= 12.0 and negros_seguidos_inicio >= 2:
        return False, (
            f"\n\n⚠️ GRAN FRAGMENTO EN NEGRO TRAS FIN DE AUDIO + IMAGEN TARDÍA:\n"
            f"Justo después de {m_c}:{s_c:02d} hay al menos {int(dur_negro_inicial)}s seguidos en negro "
            f"antes de aparecer imagen tardía/congelada al final (típico fotograma bugeado tras los créditos).\n"
            f"Es muy probable que SÍ puedas recortar en {m_c}:{s_c:02d} sin perder contenido."
        )

    return False, (
        f"\n\n🛑 ¡PELIGRO! Después de {m_c}:{s_c:02d} HAY IMAGEN ACTIVA inmediata (no está en negro).\n"
        f"Si recortas perderás contenido del episodio (usa 'Pegar audio' si tienes otra pista completa)."
    )
