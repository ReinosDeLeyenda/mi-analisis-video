import json
import os
import re
import subprocess
import sys
import threading
import urllib.request
import webbrowser
from tkinter import messagebox
from ui_overlay import mostrar_overlay, ocultar_overlay

URL_API_LATEST = "/".join(["https:/", "https://github.com", "repos", "ReinosDeLeyenda", "mi-analisis-video", "releases", "latest"])
URL_RELEASES_WEB = "/".join(["https:/", "github.com", "ReinosDeLeyenda", "mi-analisis-video", "releases", "latest"])

def obtener_version_actual():
    # 1. Si es un binario compilado por GitHub Actions, leer version_info.py generado en el build
    try:
        import version_info
        if getattr(version_info, "VERSION_BUILD", ""):
            return str(version_info.VERSION_BUILD).lstrip("vV")
    except ImportError:
        pass

    # 2. En ejecución local desde código fuente, leer el último commit de Git (buscando X.Y.Z)
    base_dir = os.path.dirname(os.path.abspath(__file__))
    try:
        flags = 0x08000000 if os.name == "nt" else 0
        res = subprocess.run(
            ["git", "log", "-n", "5", "--pretty=%s"],
            cwd=base_dir, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=5, creationflags=flags
        )
        if res.returncode == 0:
            for linea in (res.stdout or "").splitlines():
                m = re.search(r"(\d+\.\d+\.\d+)", linea)
                if m:
                    return m.group(1)
    except Exception:
        pass

    return "0.0.0"

def _parse_ver(v_str):
    nums = [int(x) for x in re.findall(r"\d+", str(v_str))]
    return tuple(nums) if nums else (0,)

def _consultar_github(ver_local):
    headers = {
        "User-Agent": f"Mozilla/5.0 (Windows NT 10.0; Win64; x64) AuditorVideos/{ver_local}",
        "Accept": "application/vnd.github+json"
    }
    try:
        req = urllib.request.Request(URL_API_LATEST, headers=headers)
        with urllib.request.urlopen(req, timeout=10) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            if raw.lstrip().startswith("{"):
                data = json.loads(raw)
                return data.get("tag_name", "").strip(), data.get("name", ""), (data.get("body") or "").strip(), data.get("html_url", URL_RELEASES_WEB)
    except Exception:
        pass

    # Respaldo por redirección directa de /releases/latest
    req_web = urllib.request.Request(URL_RELEASES_WEB, headers={"User-Agent": headers["User-Agent"]})
    with urllib.request.urlopen(req_web, timeout=10) as resp_w:
        url_final = resp_w.geturl()
        m = re.search(r"/releases/tag/([^/?#]+)", url_final)
        tag = m.group(1) if m else ""
        return tag, tag, "Nueva versión publicada en GitHub Releases.", url_final or URL_RELEASES_WEB

def buscar_actualizaciones(app, silencioso=False):
    if not silencioso:
        mostrar_overlay(app, "Buscando actualizaciones...", "Consultando GitHub Releases...")

    def _worker():
        ver_local = obtener_version_actual()
        try:
            tag, nombre_rel, notas, html_url = _consultar_github(ver_local)
            if not silencioso:
                ocultar_overlay(app)

            if tag and _parse_ver(tag) > _parse_ver(ver_local):
                def _preguntar():
                    msg = (
                        f"¡Nueva versión disponible!\n\n"
                        f"Versión instalada: v{ver_local}\n"
                        f"Última versión: {nombre_rel or tag}\n\n"
                        f"Novedades:\n{notas[:400]}\n\n"
                        f"¿Quieres abrir la página de descarga ahora?"
                    )
                    if messagebox.askyesno("Actualización Disponible", msg):
                        webbrowser.open(html_url)
                app.root.after(0, _preguntar)
            else:
                if not silencioso:
                    ver_remota = f" (Última en GitHub: {tag})" if tag else ""
                    app.root.after(0, lambda: messagebox.showinfo("Sin actualizaciones", f"Ya tienes la última versión instalada (v{ver_local}){ver_remota}."))
        except Exception as ex:
            if not silencioso:
                ocultar_overlay(app)
                app.root.after(0, lambda e=str(ex): messagebox.showerror("Error al buscar actualizaciones", f"No se pudo conectar con GitHub:\n{e}"))

    threading.Thread(target=_worker, daemon=True).start()
