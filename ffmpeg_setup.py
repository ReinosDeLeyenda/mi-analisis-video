import glob
import os
import shutil
import sys
import threading
import urllib.request
import zipfile
from tkinter import messagebox
from ui_overlay import actualizar_overlay, mostrar_overlay, ocultar_overlay

URL_FFMPEG_ZIP = "https://github.com"

def obtener_dir_base():
    if getattr(sys, "frozen", False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.abspath(__file__))

def asegurar_ffmpeg_en_path():
    base_dir = obtener_dir_base()
    path_actual = os.environ.get("PATH", "")
    if base_dir not in path_actual.split(os.pathsep):
        os.environ["PATH"] = base_dir + os.pathsep + path_actual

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

    # Si hay un archivo ffmpeg*.zip junto al binario sin descomprimir, extraerlo automáticamente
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

def verificar_o_descargar_ffmpeg(app, al_terminar_ok=None):
    if ffmpeg_disponible():
        if al_terminar_ok:
            al_terminar_ok()
        return

    if os.name != "nt":
        messagebox.showerror(
            "Falta FFmpeg",
            "No se encontró 'ffmpeg' ni 'ffprobe' en el sistema.\n\n"
            "Instálalo con tu gestor de paquetes (ej. 'brew install ffmpeg' en macOS o 'sudo apt install ffmpeg' en Linux)."
        )
        return

    resp = messagebox.askyesno(
        "FFmpeg no encontrado",
        "No se ha detectado 'ffmpeg.exe' ni 'ffprobe.exe' ni en el sistema ni junto al programa.\n\n"
        "¿Quieres descargarlos ahora automáticamente desde GitHub Releases y descomprimirlos junto al programa (~45 MB)?"
    )
    if not resp:
        return

    mostrar_overlay(app, "Descargando FFmpeg...", "Conectando con GitHub Releases...")

    def _descargar():
        base_dir = obtener_dir_base()
        zip_path = os.path.join(base_dir, "ffmpeg_temp_download.zip")
        try:
            def _progreso(bloque, tam_bloque, total):
                if total > 0:
                    mb_desc = (bloque * tam_bloque) / (1024 * 1024)
                    mb_tot = total / (1024 * 1024)
                    pct = min(100, int((bloque * tam_bloque * 100) / total))
                    actualizar_overlay(app, f"Descargando: {mb_desc:.1f} MB / {mb_tot:.1f} MB ({pct}%)", porcentaje=pct)

            urllib.request.urlretrieve(URL_FFMPEG_ZIP, zip_path, reporthook=_progreso)
            actualizar_overlay(app, "Descomprimiendo ffmpeg.exe y ffprobe.exe junto al binario...", porcentaje=100)

            ok_zip = _extraer_zip_ffmpeg(zip_path, base_dir)
            if os.path.exists(zip_path):
                os.remove(zip_path)

            asegurar_ffmpeg_en_path()
            ocultar_overlay(app)

            if ok_zip and ffmpeg_disponible():
                app.actualizar_estado_ui("✅ FFmpeg descargado y descomprimido junto al programa.")
                if al_terminar_ok:
                    app.root.after(0, al_terminar_ok)
                else:
                    app.root.after(0, lambda: messagebox.showinfo("FFmpeg Listo", "ffmpeg.exe y ffprobe.exe se han descargado y descomprimido correctamente junto al programa."))
            else:
                app.root.after(0, lambda: messagebox.showerror("Error", "El ZIP descargado no contenía ffmpeg.exe y ffprobe.exe."))
        except Exception as ex:
            if os.path.exists(zip_path):
                os.remove(zip_path)
            ocultar_overlay(app)
            app.root.after(0, lambda e=str(ex): messagebox.showerror("Error de descarga", f"No se pudo descargar FFmpeg desde GitHub:\n{e}"))

    threading.Thread(target=_descargar, daemon=True).start()
