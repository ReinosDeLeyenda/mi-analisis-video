import json
import os
import re
import sqlite3
import threading

CONFIG_FILE = "config_auditor.json"
DB_FILE = "progreso_auditor.db"

EXTENSIONES = {
    ".mp4", ".mkv", ".avi", ".mov", ".wmv", ".flv", ".webm",
    ".m4v", ".mpg", ".mpeg", ".ts", ".m2ts", ".vob", ".3gp", ".ogv"
}

FALSOS_POSITIVOS = (
    "Missing reference picture",
    "missing picture in access unit",
    "Decoding requested, but no decoder found",
    "reference picture missing during reorder",
    "File ended prematurely",
    "Overread SPS by",
    "[mjpeg",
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
    "Invalid data found when processing input",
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
            "porcentaje": "Turbo",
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