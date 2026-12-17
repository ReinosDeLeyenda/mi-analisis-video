import glob
import os
import re
import shutil
import subprocess
import sys
import threading
import urllib.request
import zipfile
from tkinter import messagebox
from ui_overlay import actualizar_overlay, mostrar_overlay, ocultar_overlay

URL_FFMPEG_ZIP = "/".join(["https:/", "github.com", "BtbN", "FFmpeg-Builds", "releases", "download", "latest", "ffmpeg-master-latest-win64-gpl.zip"])
URL_MKVTOOLNIX_RELEASES = "/".join(["https:/", "mkvtoolnix.download", "windows", "releases"]) + "/"

def obtener_dir_base():
    if getattr(sys, "frozen", False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.abspath(__file__))

def asegurar_ffmpeg_en_path():
    base_dir = obtener_dir_base()
    extra_dirs = [base_dir]
    if os.name == "nt":
        for pf in (r"C:\Program Files\MKVToolNix", r"C:\Program Files (x86)\MKVToolNix"):
            if os.path.isdir(pf):
                extra_dirs.append(pf)
    path_actual = os.environ.get("PATH", "")
    partes = path_actual.split(os.pathsep)
    for d in reversed(extra_dirs):
        if d not in partes:
            partes.insert(0, d)
    os.environ["PATH"] = os.pathsep.join(partes)

def _extraer_zip_ffmpeg(zip_path, base_dir):
    extraidos = 0
    with zipfile.ZipFile(zip_path, "r") as zf:
        for member in zf.namelist():
            nombre_archivo = os.path.basename(member)
            if nombre_archivo.lower() in ("ffmpeg.exe", "ffprobe.exe"):
                destino = os.path.join(base_dir, nombre_archivo)
                with zf.open(member) as src, open(destino, "wb") as dst:
                    shutil.copyfileobj(src, dst)
                extraidos += 1
    return extraidos >= 2

def ffmpeg_disponible():
    asegurar_ffmpeg_en_path()
    if shutil.which("ffmpeg") and shutil.which("ffprobe"):
        return True
    base_dir = obtener_dir_base()
    for z_local in glob.glob(os.path.join(base_dir, "ffmpeg*.zip")):
        try:
            if _extraer_zip_ffmpeg(z_local, base_dir):
                os.remove(z_local)
                asegurar_ffmpeg_en_path()
                if shutil.which("ffmpeg") and shutil.which("ffprobe"):
                    return True
        except Exception:
            pass
    return False

def mkvmerge_disponible():
    asegurar_ffmpeg_en_path()
    return bool(shutil.which("mkvmerge"))

def _descargar_con_progreso(url, destino, app, etiqueta):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AuditorVideos/1.0"})
    with urllib.request.urlopen(req, timeout=30) as resp, open(destino, "wb") as out_f:
        total = int(resp.headers.get("Content-Length", 0) or 0)
        descargado = 0
        while True:
            chunk = resp.read(65536)
            if not chunk:
                break
            out_f.write(chunk)
            descargado += len(chunk)
            if total > 0:
                mb_d = descargado / (1024 * 1024)
                mb_t = total / (1024 * 1024)
                pct = min(100, int((descargado * 100) / total))
                actualizar_overlay(app, f"{etiqueta}: {mb_d:.1f} MB / {mb_t:.1f} MB ({pct}%)", porcentaje=pct)

def _obtener_url_mkvmerge_win64():
    url_win = "/".join(["https:/", "mkvtoolnix.download", "downloads.html"])
    req = urllib.request.Request(url_win, headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"})
    with urllib.request.urlopen(req, timeout=15) as resp:
        html = resp.read().decode("utf-8", errors="replace")
    # Buscar enlace directo a cualquier paquete portable 64-bit (.7z o .zip)
    m = re.search(r'href="([^"]*64-bit[^"]*\.(?:7z|zip))"', html, re.IGNORECASE)
    if m:
        href = m.group(1)
        if href.startswith("http"):
            return href
        base = "/".join(["https:/", "mkvtoolnix.download"])
        return f"{base}/{href.lstrip('/')}"
    # Segundo intento: página de índice /windows/releases/
    req2 = urllib.request.Request(URL_MKVTOOLNIX_RELEASES, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req2, timeout=15) as resp2:
        html2 = resp2.read().decode("utf-8", errors="replace")
    vers = re.findall(r'href="(\d+\.\d+(?:\.\d+)?)/?"', html2)
    if vers:
        ultima = sorted(vers, key=lambda v: [int(x) for x in v.split(".")])[-1]
        return f"{URL_MKVTOOLNIX_RELEASES}{ultima}/mkvtoolnix-64-bit-{ultima}.7z"
    return None

def _extraer_mkvmerge_7z(archive_path, base_dir):
    tmp_ext = os.path.join(base_dir, "_tmp_mkvmerge_ext")
    if os.path.exists(tmp_ext):
        shutil.rmtree(tmp_ext, ignore_errors=True)
    os.makedirs(tmp_ext, exist_ok=True)
    flags = 0x08000000 if os.name == "nt" else 0
    try:
        herramientas = []
        if shutil.which("tar"):
            herramientas.append(["tar", "-xf", archive_path, "-C", tmp_ext])
        for z7 in (shutil.which("7z"), r"C:\Program Files\7-Zip\7z.exe", r"C:\Program Files (x86)\7-Zip\7z.exe"):
            if z7 and os.path.isfile(z7):
                herramientas.append([z7, "x", archive_path, f"-o{tmp_ext}", "-y"])
        for cmd in herramientas:
            r = subprocess.run(cmd, capture_output=True, timeout=60, creationflags=flags)
            if r.returncode == 0:
                for rd, _, files in os.walk(tmp_ext):
                    for fn in files:
                        if fn.lower() == "mkvmerge.exe":
                            shutil.copy2(os.path.join(rd, fn), os.path.join(base_dir, "mkvmerge.exe"))
                            return True
    finally:
        shutil.rmtree(tmp_ext, ignore_errors=True)
    return False

def verificar_o_descargar_ffmpeg(app, al_terminar_ok=None):
    falta_ff = not ffmpeg_disponible()
    falta_mkv = (os.name == "nt") and (not mkvmerge_disponible())

    if not falta_ff and not falta_mkv:
        if al_terminar_ok:
            al_terminar_ok()
        return

    if os.name != "nt":
        messagebox.showerror(
            "Faltan herramientas multimedia",
            "No se encontró 'ffmpeg' o 'ffprobe' en el sistema.\n\n"
            "Instala ffmpeg (y opcionalmente mkvtoolnix) con tu gestor de paquetes."
        )
        return

    faltantes = []
    if falta_ff:
        faltantes.append("• FFmpeg (ffmpeg.exe + ffprobe.exe)")
    if falta_mkv:
        faltantes.append("• MKVToolNix (mkvmerge.exe, necesario para Reparación Profunda)")

    resp = messagebox.askyesno(
        "Componentes necesarios no encontrados",
        "Faltan los siguientes componentes necesarios junto al programa o en el sistema:\n\n" +
        "\n".join(faltantes) +
        "\n\n¿Quieres descargarlos e instalarlos automáticamente ahora junto al programa?"
    )
    if not resp:
        return

    mostrar_overlay(app, "Descargando herramientas...", "Preparando descarga...")

    def _descargar():
        base_dir = obtener_dir_base()
        zip_ff = os.path.join(base_dir, "ffmpeg_temp_download.zip")
        arc_mkv = os.path.join(base_dir, "mkvmerge_temp_download.7z")
        errores = []
        try:
            if falta_ff:
                try:
                    _descargar_con_progreso(URL_FFMPEG_ZIP, zip_ff, app, "Descargando FFmpeg")
                    actualizar_overlay(app, "Extrayendo ffmpeg.exe y ffprobe.exe...", porcentaje=100)
                    if not _extraer_zip_ffmpeg(zip_ff, base_dir):
                        errores.append("El archivo ZIP de FFmpeg no contenía ffmpeg.exe y ffprobe.exe.")
                except Exception as ex_f:
                    errores.append(f"FFmpeg: {ex_f}")
                finally:
                    if os.path.exists(zip_ff):
                        try: os.remove(zip_ff)
                        except Exception: pass

            if falta_mkv:
                try:
                    actualizar_overlay(app, "Buscando última versión de MKVToolNix...", porcentaje=0)
                    url_mkv = _obtener_url_mkvmerge_win64()
                    if url_mkv:
                        _descargar_con_progreso(url_mkv, arc_mkv, app, "Descargando MKVToolNix")
                        actualizar_overlay(app, "Extrayendo mkvmerge.exe...", porcentaje=100)
                        if not _extraer_mkvmerge_7z(arc_mkv, base_dir):
                            errores.append("No se pudo extraer mkvmerge.exe del paquete de MKVToolNix.")
                    else:
                        errores.append("No se pudo localizar la descarga de MKVToolNix.")
                except Exception as ex_m:
                    errores.append(f"MKVToolNix: {ex_m}")
                finally:
                    if os.path.exists(arc_mkv):
                        try: os.remove(arc_mkv)
                        except Exception: pass

            asegurar_ffmpeg_en_path()
            ocultar_overlay(app)

            if not errores and ffmpeg_disponible():
                app.actualizar_estado_ui("✅ Herramientas multimedia instaladas correctamente.")
                if al_terminar_ok:
                    app.root.after(0, al_terminar_ok)
                else:
                    app.root.after(0, lambda: messagebox.showinfo("Herramientas Listas", "FFmpeg y MKVToolNix (mkvmerge.exe) se han descargado correctamente junto al programa."))
            else:
                msg_err = "\n".join(errores) if errores else "Error desconocido."
                app.root.after(0, lambda m=msg_err: messagebox.showerror("Error de descarga", f"No se pudieron completar todas las descargas:\n\n{m}"))
        except Exception as ex:
            ocultar_overlay(app)
            app.root.after(0, lambda e=str(ex): messagebox.showerror("Error de descarga", str(e)))

    threading.Thread(target=_descargar, daemon=True).start()