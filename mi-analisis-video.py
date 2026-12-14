import os
import json
import subprocess
import concurrent.futures
import csv
from pathlib import Path

# ================= CONFIGURACIÓN =================
RUTAS_A_ESCANEAR = [
    r"D:\Videos",
    r"E:\Peliculas"
]

# Extensiones de vídeo a analizar
EXTENSIONES = {".mp4", ".mkv", ".avi", ".mov", ".wmv", ".flv", ".webm", ".m4v", ".ts"}

# Porcentaje de muestreo:
# 10 = analiza puntos cada 10% (0%, 10%, 20%... 100%) -> 11 puntos de control
# 0  = solo analiza metadatos (instantáneo, no detecta cortes a mitad de vídeo)
# 100 = analiza el archivo completo de principio a fin (muy lento, máxima precisión)
PASO_PORCENTAJE = 10

# Segundos que se decodifican en cada punto de control (ej. 2 segundos por cada salto)
SEGUNDOS_POR_MUESTRA = 2

# Aceleración por hardware:
# "auto" (recomendado), "cuda" (NVIDIA), "d3d11va" (Windows AMD/Intel/NVIDIA), 
# "vaapi" (Linux), "videotoolbox" (Mac), o None (solo CPU)
HWACCEL = "auto"

# Hilos simultáneos (si usas GPU, 3 o 4 es ideal para no saturar el chip decodificador)
MAX_HILOS = 4

# Archivo de salida con los resultados
ARCHIVO_REPORTE = "reporte_videos_corruptos.csv"
# =================================================


def obtener_info_streams(ruta_video):
    """Usa ffprobe para verificar pistas de audio/vídeo y obtener la duración."""
    cmd = [
        "ffprobe",
        "-v", "error",
        "-show_entries", "format=duration:stream=codec_type",
        "-of", "json",
        str(ruta_video)
    ]
    try:
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
        if res.returncode != 0:
            return None, f"Error ffprobe: {res.stderr.strip()}"
        
        datos = json.loads(res.stdout)
        streams = datos.get("streams", [])
        tiene_video = any(s.get("codec_type") == "video" for s in streams)
        tiene_audio = any(s.get("codec_type") == "audio" for s in streams)
        duracion = float(datos.get("format", {}).get("duration", 0))
        
        return {
            "tiene_video": tiene_video,
            "tiene_audio": tiene_audio,
            "duracion": duracion
        }, None
    except subprocess.TimeoutExpired:
        return None, "Timeout al leer cabecera (archivo muy dañado)"
    except Exception as e:
        return None, f"Excepción leyendo metadatos: {str(e)}"


def verificar_segmento(ruta_video, inicio_seg, duracion_seg):
    """Decodifica un fragmento de vídeo con GPU buscando errores críticos."""
    cmd = ["ffmpeg", "-v", "error", "-xerror"]
    
    if HWACCEL:
        cmd.extend(["-hwaccel", HWACCEL])
        
    cmd.extend([
        "-ss", str(inicio_seg),
        "-i", str(ruta_video),
        "-t", str(duracion_seg),
        "-f", "null", "-"
    ])
    
    try:
        # Timeout generoso por si el disco duro es lento o el archivo se atasca
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
        if res.returncode != 0 or res.stderr.strip():
            error_msg = res.stderr.strip().splitlines()
            primer_error = error_msg[0] if error_msg else "Error de decodificación desconocido"
            return False, f"Fallo en segundo {int(inicio_seg)}: {primer_error}"
        return True, None
    except subprocess.TimeoutExpired:
        return False, f"Bloqueo (Timeout) al reproducir en el segundo {int(inicio_seg)}"
    except Exception as e:
        return False, f"Excepción en segundo {int(inicio_seg)}: {str(e)}"


def analizar_archivo(ruta_video):
    """Función principal que evalúa un archivo de vídeo completo."""
    problemas = []
    info, err_meta = obtener_info_streams(ruta_video)
    
    if err_meta:
        return str(ruta_video), "CORRUPTO_CABECERA", err_meta

    if not info["tiene_video"]:
        problemas.append("Sin pista de vídeo")
    if not info["tiene_audio"]:
        problemas.append("Sin pista de audio")

    duracion = info["duracion"]
    if duracion <= 0:
        problemas.append("Duración inválida (0s)")
        return str(ruta_video), "ERROR_DURACION", " | ".join(problemas)

    # Si PASO_PORCENTAJE es 0, solo revisamos pistas y cabeceras
    if PASO_PORCENTAJE > 0 and info["tiene_video"]:
        if PASO_PORCENTAJE >= 100:
            # Escaneo completo de principio a fin
            ok, err_seg = verificar_segmento(ruta_video, 0, duracion)
            if not ok:
                problemas.append(err_seg)
        else:
            # Muestreo por porcentajes (ej. 0%, 10%, 20%... hasta el final)
            puntos = list(range(0, 100, PASO_PORCENTAJE))
            # Añadimos un punto justo antes del final (ej. 98%) para asegurar que llega al cierre
            if 98 not in puntos:
                puntos.append(98)

            for pct in puntos:
                segundo_objetivo = (duracion * pct) / 100.0
                # Evitar pasarse de la duración total
                if segundo_objetivo + SEGUNDOS_POR_MUESTRA > duracion:
                    segundo_objetivo = max(0, duracion - SEGUNDOS_POR_MUESTRA)
                
                ok, err_seg = verificar_segmento(ruta_video, segundo_objetivo, SEGUNDOS_POR_MUESTRA)
                if not ok:
                    problemas.append(f"[{pct}%] {err_seg}")
                    # Si ya falló en un minuto, cortamos el análisis de este archivo para ahorrar tiempo
                    break

    if problemas:
        return str(ruta_video), "CON_ERRORES", " | ".join(problemas)
    return str(ruta_video), "OK", "Sin problemas detectados"


def buscar_videos(rutas):
    """Recorre recursivamente los discos/carpetas buscando archivos de vídeo."""
    archivos = []
    for ruta_base in rutas:
        path_obj = Path(ruta_base)
        if not path_obj.exists():
            print(f"[AVISO] La ruta no existe y será ignorada: {ruta_base}")
            continue
        for root, _, files in os.walk(path_obj):
            for file in files:
                if Path(file).suffix.lower() in EXTENSIONES:
                    archivos.append(Path(root) / file)
    return archivos


def main():
    print("Buscando archivos de vídeo en las rutas configuradas...")
    videos = buscar_videos(RUTAS_A_ESCANEAR)
    total = len(videos)
    print(f"Se encontraron {total} vídeos. Iniciando análisis con {MAX_HILOS} hilos (GPU: {HWACCEL})...\n")

    if total == 0:
        return

    resultados_erroneos = []
    procesados = 0

    with concurrent.futures.ThreadPoolExecutor(max_workers=MAX_HILOS) as executor:
        futuros = {executor.submit(analizar_archivo, v): v for v in videos}
        
        for futuro in concurrent.futures.as_completed(futuros):
            procesados += 1
            ruta, estado, detalle = futuro.result()
            
            if estado != "OK":
                print(f"[{procesados}/{total}] ❌ {estado}: {ruta} -> {detalle}")
                resultados_erroneos.append([ruta, estado, detalle])
            else:
                # Imprime progreso limpio cada 10 archivos para no saturar la consola
                if procesados % 10 == 0 or procesados == total:
                    print(f"[{procesados}/{total}] Analizando... ({len(resultados_erroneos)} fallos detectados)")

    # Guardar reporte en CSV
    with open(ARCHIVO_REPORTE, mode="w", newline="", encoding="utf-8-sig") as f:
        writer = csv.writer(f, delimiter=";")
        writer.writerow(["Ruta del Archivo", "Estado", "Detalle del Error"])
        writer.writerows(resultados_erroneos)

    print(f"\nAnálisis finalizado. Se encontraron {len(resultados_erroneos)} archivos con problemas.")
    print(f"Reporte guardado en: {os.path.abspath(ARCHIVO_REPORTE)}")


if __name__ == "__main__":
    main()
