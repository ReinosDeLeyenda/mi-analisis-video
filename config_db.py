import sys
import json
import os
import re
import sqlite3
import threading

def _obtener_dir_datos():
    base_app = os.path.dirname(os.path.abspath(sys.executable if getattr(sys, "frozen", False) else __file__))
    if os.access(base_app, os.W_OK): return base_app
    dir_datos = os.path.join(os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"), "AuditorVideos")
    os.makedirs(dir_datos, exist_ok=True)
    return dir_datos

DIR_DATOS_APP = _obtener_dir_datos()
CONFIG_FILE = os.path.join(DIR_DATOS_APP, "config_auditor.json")
DB_FILE = os.path.join(DIR_DATOS_APP, "progreso_auditor.db")

EXTENSIONES = {
    ".mp4", ".mkv", ".avi", ".mov", ".wmv", ".flv", ".webm",
    ".m4v", ".mpg", ".mpeg", ".ts", ".m2ts", ".vob", ".3gp", ".ogv"
}

FALSOS_POSITIVOS = (
    "PPS id out of range",
    "SPS 0 does not exist",
    "Profile 5 RPUs should not use NLQ",
    "Missing reference picture",
    "missing picture in access unit",
    "Decoding requested, but no decoder found",
    "reference picture missing during reorder",
    "File ended prematurely",
    "Overread SPS by",
    "[mjpeg",
    "[png",
    "Invalid frame dimensions 0x0",
    "SEI type 5 size",
    "VPS 0 does not exist",
    "Profile 5 RPUs should not use NLU",
    "Invalid NAL unit size (1296050668",
    "no keyframe",
    "Header missing",
    "non-existing PPS",
    "reordering_of_pic_nums_idc",
    "ignoring pic cod ext",
    "libaom-av1",
    "Cannot determine format of input",
    "wrapped_avframe",
    "Nothing was written into output file",
    "reference count 1 overflow",
    "no frame!",
    "Referenced QT chapter track not found",
    "Header truncated",
    "header damaged",
    "time_increment_bits",
    "forcing low_delay flag",
    "non monotonically",
    "Last message repeated",
    "co located POCs unavailable",
    "low_delay flag set incorrectly",
    "deprecated pixel format used",
    "ac-tex damaged",
    "Error submitting packet to decoder",
    
    "skipping samples due to side data",
    "Could not find ref with POC",
    "mmco: unref short failure",
    "Input buffer exhausted before END element found",
    "is out-of-range",
    "Error constructing the frame RPS",
    "number of reference frames"
)

MICRO_ERRORES = (
    "big_values too big",
    "invalid block type",
    "invalid frame size",
    "invalid bitstream id",
    "error decoding the audio block",
    "new coupling coordinates must be present",
    "Error while decoding MPEG audio frame",
    "unable to determine channel mode",
    "new bit allocation info must be present",
    "invalid coupling range",
    "Decode error rate",
    "exceeds containing master element",
    "invalid as first byte of an ebml number",
    "luma_log2_weight_denom",
    "ignoring overflow at",
    "left block unavailable",
    "new coupling strategy",
    "invalid spectral extension",
    "invalid or unsupported",
    "invalid new backstep",
    "Prediction is not allowed in AAC-LC",
    "invalid sample rate",
    "Reserved bit set",
    "env_facs_q",
    "noise_facs_q",
    "ps extension overflow",
    "border_position non monotone",
    "illegal icc",
    "illegal iid",
    "is reserved",
    "PS bits actually read",
    "dec:mp3float",
    "Error at MB:",
    "corrupt decoded frame",
    "incomplete frame",
    "Truncating packet of size"
)
MICRO_ERRORES_AUDIO = MICRO_ERRORES

def censurar_ruta(ruta):
    ruta_cens = re.sub(r'^[A-Za-z]:\\Users\\[^\\]+', '~', ruta, flags=re.IGNORECASE)
    ruta_cens = re.sub(r'^/(?:Users|home)/[^/]+', '~', ruta_cens)
    return ruta_cens

class GestorPersistencia:
    def __init__(self):
        self.db_lock = threading.Lock()
        self.init_db()

    def init_db(self):
        with self.db_lock, sqlite3.connect(DB_FILE) as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS archivos_analizados (
                    ruta TEXT PRIMARY KEY,
                    tamano INTEGER,
                    estado TEXT,
                    detalle TEXT,
                    fecha TEXT
                )
            """)
            conn.commit()

    def cargar_config(self):
        default = {
            "rutas": [],
        "carpetas_ignoradas": [],
            "porcentaje": "Fast",
            "segundos": 2,
            "hwaccel": "auto",
            "hilos": 4,
            "ignorar_microerrores": True
        }
        if os.path.exists(CONFIG_FILE):
            try:
                with open(CONFIG_FILE, "r", encoding="utf-8") as f:
                    default.update(json.load(f))
            except Exception:
                pass
        return default

    def guardar_config(self, cfg):
        try:
            with open(CONFIG_FILE, "w", encoding="utf-8") as f:
                json.dump(cfg, f, indent=2, ensure_ascii=False)
        except Exception:
            pass

    def guardar_metadatos_media(self, ruta, duracion, resolucion, idiomas):
        with self.db_lock, sqlite3.connect(DB_FILE) as conn:
            conn.execute(
                "INSERT OR REPLACE INTO metadatos_media (ruta, duracion, resolucion, idiomas) VALUES (?, ?, ?, ?)",
                (ruta, duracion, resolucion, idiomas)
            )
            conn.commit()

    def obtener_analizados(self):
        res = {}
        with self.db_lock, sqlite3.connect(DB_FILE) as conn:
            cur = conn.execute("SELECT ruta, tamano, estado, detalle FROM archivos_analizados")
            for ruta, tam, est, det in cur.fetchall():
                res[os.path.normpath(ruta)] = (tam, est, det)
        return res

    def guardar_resultado(self, ruta, tamano, estado, detalle):
        with self.db_lock, sqlite3.connect(DB_FILE) as conn:
            conn.execute(
                "INSERT OR REPLACE INTO archivos_analizados (ruta, tamano, estado, detalle, fecha) VALUES (?, ?, ?, ?, datetime('now', 'localtime'))",
                (os.path.normpath(ruta), tamano, estado, detalle)
            )
            conn.commit()

    def eliminar_registro(self, ruta):
        with self.db_lock, sqlite3.connect(DB_FILE) as conn:
            conn.execute("DELETE FROM archivos_analizados WHERE ruta = ?", (os.path.normpath(ruta),))
            conn.commit()

    def borrar_todo(self):
        with self.db_lock, sqlite3.connect(DB_FILE) as conn:
            conn.execute("DELETE FROM archivos_analizados")
            conn.commit()

def formatear_tamano(tam_bytes):
    if tam_bytes is None or tam_bytes < 0:
        return "N/A"
    if tam_bytes >= 1024 ** 3:
        return f"{tam_bytes / (1024 ** 3):.2f} GB"
    if tam_bytes >= 1024 ** 2:
        return f"{tam_bytes / (1024 ** 2):.1f} MB"
    if tam_bytes >= 1024:
        return f"{tam_bytes / 1024:.0f} KB"
    return f"{tam_bytes} B"
def debe_ocultar_detalle(detalle, ignorar_micro, umbral_audio_pct):
    import re
    partes = [p.strip() for p in detalle.split("|") if p.strip()]
    if not partes:
        return False
    for p in partes:
        if ignorar_micro and (any(m.lower() in p.lower() for m in MICRO_ERRORES) or ("invalid nal unit size" in p.lower() and detalle.lower().count("invalid nal unit size") == 1)):
            continue
        if p.startswith("Post-audio:") and any("Audio [" in x and "incompleto" in x for x in partes):
            continue
        m_aud = re.search(r"Audio \[.*?\] incompleto \((?:-[\d\.]+%,\s*)?(\d+:\d+(?::\d+)?) vs vídeo (\d+:\d+(?::\d+)?)", p)
        if m_aud and umbral_audio_pct > 0:
            def _a_seg(ts):
                pts = [int(x) for x in ts.split(":")]
                return pts[0]*3600 + pts[1]*60 + pts[2] if len(pts) == 3 else pts[0]*60 + pts[1]
            dur_a = _a_seg(m_aud.group(1))
            dur_v = _a_seg(m_aud.group(2))
            if dur_v > 0:
                pct_falta = ((dur_v - dur_a) / dur_v) * 100.0
                if pct_falta <= umbral_audio_pct:
                    continue
        return False
    return True
def formatear_duracion_columna(detalle):
    import re
    def _to_seg(t_str):
        partes = [int(x) for x in t_str.split(":")]
        if len(partes) == 3:
            return partes[0] * 3600 + partes[1] * 60 + partes[2]
        return partes[0] * 60 + partes[1]

    m = re.search(r"incompleto \((?:-[\d\.]+%,\s*)?(\d+:\d+(?::\d+)?) vs vídeo (\d+:\d+(?::\d+)?)", detalle)
    if not m:
        m = re.search(r"Vídeo(?:/Audio)?: (\d+:\d+(?::\d+)?)(?:\s*\[\d+ frames\])? vs Contenedor: (\d+:\d+(?::\d+)?)", detalle)
    if not m:
        m = re.search(r"corte en (\d+:\d+(?::\d+)?) vs cabecera (\d+:\d+(?::\d+)?)", detalle)

    if m:
        seg_a = _to_seg(m.group(1))
        seg_v = _to_seg(m.group(2))
        pct = ((seg_v - seg_a) / seg_v * 100.0) if seg_v > 0 else 0.0
        return f"{fmt_hms(seg_v)} / {fmt_hms(seg_a)} (-{pct:.1f}%)"

    return "—"
def fmt_hms(seg):
    s = max(0, int(seg))
    h, rem = divmod(s, 3600)
    m, sec = divmod(rem, 60)
    return f"{h:02d}:{m:02d}:{sec:02d}" if h > 0 else f"{m:02d}:{sec:02d}"
def clasificar_severidad(estado, detalle):
    det_low = (detalle or "").lower()
    est_up = (estado or "").upper()

    # 1. NARANJA: Recortables / reparables de duración sin duda
    m_tiempos = re.findall(r"Audio \[.*?\] incompleto \(-[\d\.]+%, (\d+:\d+(?::\d+)?) vs vídeo (\d+:\d+(?::\d+)?)\)", det_low)
    if len(m_tiempos) >= 2 and len({x[0] for x in m_tiempos}) == 1 and "post-audio: imagen activa" not in det_low:
        return "recortable"
    if any(k in det_low for k in (
        "pantalla en negro (recortable)",
        "-> recortable",
        "duración de vídeo incorrecta en cabecera",
        "pista de audio secundaria estira el archivo",
        "todas las pistas acaban antes",
        "contenedor estirado por subtítulos",
        "contenedor más largo que vídeo y audio",
        "sin fotogramas reales",
        "negro + inicio de otro programa"
    )):
        return "recortable"

    # 2. ROJO: Corruptos graves, DRM, sin pistas, truncados o bloques EBML/H264 rotos (reemplazar fuente)
    if est_up == "CORRUPTO_CABECERA" or len(re.findall(r"\[\d+%", det_low)) >= 2 or any(k in det_low for k in (
        "drm", "enca", "sin pista de audio", "sin pista de vídeo", "sin pistas",
        "timeout decodificando", "vídeo truncado/corrupto",
        "vídeo truncado / incompleto",
        "buscar otra fuente", 
           "cabac", "error while decoding mb",
        "moov atom not found", "invalid data found"
    )):
        return "critico"

    # 3. AMARILLO: Conviene revisar (audio incompleto, imagen activa post-audio, etc.)
    return "revisar"
def formatear_estado_visual(estado, detalle):
    sev = clasificar_severidad(estado, detalle)
    if sev == "recortable":
        return f"🟠 {estado}"
    if sev == "critico":
        return f"🔴 {estado}"
    return f"🟡 {estado}"