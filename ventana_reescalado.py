import time
from PIL import Image, ImageTk
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import tkinter as tk
import urllib.request
import zipfile
from tkinter import filedialog, messagebox, ttk
from config_db import censurar_ruta, fmt_hms, formatear_tamano
from ffmpeg_setup import obtener_dir_base
from motor_ffmpeg import subprocess_flags
from ui_overlay import actualizar_overlay, mostrar_overlay, ocultar_overlay
from ui_tema import obtener_paleta

URL_REALESRGAN_ZIP = "/".join([
    "https:/", "github.com", "xinntao", "Real-ESRGAN", "releases", "download",
    "v0.2.5.0", "realesrgan-ncnn-vulkan-20220424-windows.zip"
])

def _buscar_o_instalar_realesrgan(app):
    base_dir = obtener_dir_base()
    exe_name = "realesrgan-ncnn-vulkan.exe" if os.name == "nt" else "realesrgan-ncnn-vulkan"
    ruta_local = os.path.join(base_dir, "realesrgan", exe_name)
    if os.path.isfile(ruta_local):
        return ruta_local
    en_path = shutil.which(exe_name)
    if en_path:
        return en_path

    if os.name != "nt":
        return None

    resp_ev = [False]
    ev = threading.Event()
    def _preg():
        resp_ev[0] = messagebox.askyesno(
            "Descargar motor IA Real-ESRGAN",
            "Para usar el modo IA Neuronal se necesita 'realesrgan-ncnn-vulkan' (~35 MB, gratuito y portable por GPU Vulkan).\n\n"
            "¿Quieres descargarlo e instalarlo automáticamente junto al programa ahora?"
        )
        ev.set()
    app.root.after(0, _preg)
    ev.wait()
    if not resp_ev[0]:
        return None

    dest_dir = os.path.join(base_dir, "realesrgan")
    os.makedirs(dest_dir, exist_ok=True)
    zip_tmp = os.path.join(base_dir, "realesrgan_tmp.zip")
    try:
        actualizar_overlay(app, "Descargando Real-ESRGAN Vulkan (~35 MB)...", porcentaje=10)
        req = urllib.request.Request(URL_REALESRGAN_ZIP, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=45) as resp, open(zip_tmp, "wb") as out_f:
            tot = int(resp.headers.get("Content-Length", 0) or 0)
            desc = 0
            while True:
                blk = resp.read(65536)
                if not blk:
                    break
                out_f.write(blk)
                desc += len(blk)
                if tot > 0:
                    pct = min(100, int((desc * 100) / tot))
                    actualizar_overlay(app, f"Descargando Real-ESRGAN: {desc/(1024*1024):.1f} MB ({pct}%)", porcentaje=pct)

        actualizar_overlay(app, "Extrayendo motor IA y modelos...", porcentaje=100)
        with zipfile.ZipFile(zip_tmp, "r") as zf:
            zf.extractall(dest_dir)
        # Si quedó dentro de una subcarpeta, mover su contenido a dest_dir
        for root_d, _, files in os.walk(dest_dir):
            if exe_name in files and root_d != dest_dir:
                for item in os.listdir(root_d):
                    shutil.move(os.path.join(root_d, item), os.path.join(dest_dir, item))
                break
        return ruta_local if os.path.isfile(ruta_local) else None
    finally:
        if os.path.exists(zip_tmp):
            try: os.remove(zip_tmp)
            except Exception: pass

def _obtener_info_origen(ruta_video):
    tam = os.path.getsize(ruta_video) if os.path.exists(ruta_video) else 0
    cmd = [
        "ffprobe", "-v", "error",
        "-show_entries", "format=duration,bit_rate:stream=codec_type,codec_name,width,height,r_frame_rate",
        "-of", "json", ruta_video
    ]
    res = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=15, creationflags=subprocess_flags())
    datos = json.loads(res.stdout or "{}")
    fmt = datos.get("format", {})
    streams = datos.get("streams", [])
    vids = [s for s in streams if s.get("codec_type") == "video"]
    auds = [s for s in streams if s.get("codec_type") == "audio"]
    subs = [s for s in streams if s.get("codec_type") == "subtitle"]

    dur = float(fmt.get("duration", 0) or 0)
    br = int(fmt.get("bit_rate", 0) or 0)
    w, h, codec, fps = 0, 0, "?", "?"
    if vids:
        v = vids[0]
        w, h = int(v.get("width", 0) or 0), int(v.get("height", 0) or 0)
        codec = v.get("codec_name", "?").upper()
        fps = v.get("r_frame_rate", "?")

    return {
        "tam": tam, "dur": dur, "br": br, "w": w, "h": h,
        "codec": codec, "fps": fps, "n_aud": len(auds), "n_sub": len(subs)
    }

def abrir_dialogo_reescalado(app):
    ruta_inicial = app._ruta_sel() if hasattr(app, "_ruta_sel") else None
    if not ruta_inicial or not os.path.exists(ruta_inicial):
        ruta_inicial = filedialog.askopenfilename(
            title="Selecciona el vídeo a reescalar",
            filetypes=[("Vídeos", "*.mkv *.mp4 *.avi *.mov *.wmv *.flv *.webm *.m4v *.ts"), ("Todos", "*.*")]
        )
    if not ruta_inicial or not os.path.exists(ruta_inicial):
        return

    info = _obtener_info_origen(ruta_inicial)

    oscuro = bool(getattr(app, "var_modo_oscuro", None) and app.var_modo_oscuro.get())
    pal = obtener_paleta(oscuro)

    win = tk.Toplevel(app.root)
    win.title("✨ Reescalar Vídeo (FFmpeg Rápido o IA Real-ESRGAN)")
    win.geometry("600x490")
    win.resizable(False, False)
    win.configure(bg=pal["bg"])

    frm = ttk.Frame(win, padding="14")
    frm.pack(fill=tk.BOTH, expand=True)

    # Ficha técnica del vídeo original
    f_info = ttk.LabelFrame(frm, text="📄 Detalles del Vídeo Original", padding="8")
    f_info.pack(fill=tk.X, pady=(0, 8))

    br_txt = f"{info['br'] // 1000} kbps" if info["br"] > 0 else "N/D"
    res_txt = f"{info['w']}x{info['h']} ({info['h']}p)" if info["h"] > 0 else "Desconocida"
    det_origen = (
        f"Archivo: {os.path.basename(ruta_inicial)}\n"
        f"Resolución actual: {res_txt} | Códec: {info['codec']} | FPS: {info['fps']}\n"
        f"Duración: {fmt_hms(info['dur'])} | Tamaño: {formatear_tamano(info['tam'])} | Bitrate: {br_txt}\n"
        f"Pistas incluidas: {info['n_aud']} audio(s) y {info['n_sub']} subtítulo(s)"
    )
    ttk.Label(f_info, text=det_origen, font=("Segoe UI", 9), justify=tk.LEFT).pack(anchor="w")

    # Motor de reescalado
    f_modo = ttk.LabelFrame(frm, text="1. Motor de Reescalado", padding="8")
    f_modo.pack(fill=tk.X, pady=(0, 8))
    var_modo = tk.StringVar(value="ffmpeg")
    ttk.Radiobutton(f_modo, text="⚡ Rápido GPU/CPU (FFmpeg Lanczos + Nitidez) — ~1-2 min", variable=var_modo, value="ffmpeg").pack(anchor="w", pady=2)
    ttk.Radiobutton(f_modo, text="🧠 IA Neuronal Anime (Real-ESRGAN x4plus-anime, Vulkan GPU)", variable=var_modo, value="ia_anime").pack(anchor="w", pady=2)
    ttk.Radiobutton(f_modo, text="🎬 IA Neuronal Imagen Real / Cine (Real-ESRGAN x4plus, Vulkan GPU)", variable=var_modo, value="ia_real").pack(anchor="w", pady=2)

    # Resolución destino (480p, 720p, 1080p, 4K)
    f_res = ttk.LabelFrame(frm, text="2. Resolución Destino (mantiene proporción original)", padding="8")
    f_res.pack(fill=tk.X, pady=(0, 10))

    # Sugerir resolución automáticamente según el alto original
    h_orig = info["h"]
    if 0 < h_orig < 400:
        def_alto = "480"
    elif 0 < h_orig < 650:
        def_alto = "720"
    else:
        def_alto = "1080"

    var_alto = tk.StringVar(value=def_alto)
    grid_res = ttk.Frame(f_res)
    grid_res.pack(fill=tk.X)
    ttk.Radiobutton(grid_res, text="480p SD (ideal para 240p/360p)", variable=var_alto, value="480").grid(row=0, column=0, sticky="w", padx=(0, 18), pady=2)
    ttk.Radiobutton(grid_res, text="720p HD (ideal para 360p/480p)", variable=var_alto, value="720").grid(row=0, column=1, sticky="w", pady=2)
    ttk.Radiobutton(grid_res, text="1080p Full HD (estándar)", variable=var_alto, value="1080").grid(row=1, column=0, sticky="w", padx=(0, 18), pady=2)
    ttk.Radiobutton(grid_res, text="4K UHD (2160p)", variable=var_alto, value="2160").grid(row=1, column=1, sticky="w", pady=2)

    def _iniciar():
        modo = var_modo.get()
        alto = int(var_alto.get())
        win.destroy()
        _lanzar_reescalado_hilo(app, ruta_inicial, modo, alto)

    btn_f = ttk.Frame(frm)
    btn_f.pack(fill=tk.X, pady=(4, 0))
    ttk.Button(btn_f, text="✨ Iniciar Reescalado", command=_iniciar).pack(side=tk.LEFT)
    ttk.Button(btn_f, text="Cancelar", command=win.destroy).pack(side=tk.RIGHT)

def _lanzar_reescalado_hilo(app, ruta_video, modo, alto_obj):
    nombre = os.path.basename(ruta_video)
    base, _ = os.path.splitext(ruta_video)
    etiq_res = "4K" if alto_obj >= 2160 else f"{alto_obj}p"
    etiq_ia = "_IA" if modo.startswith("ia_") else ""
    salida = f"{base}_{etiq_res}{etiq_ia}_reescalado.mkv"

    cancel_ev = threading.Event()
    proc_activo = [None]
    estado_prev = {"dir_out": None, "total_frames": 0, "fase": "Preparando...", "t_inicio": time.monotonic(), "fps_str": "24000/1001"}

    oscuro = bool(getattr(app, "var_modo_oscuro", None) and app.var_modo_oscuro.get())
    pal = obtener_paleta(oscuro)
    win_prev = tk.Toplevel(app.root)
    win_prev.title(f"👁️ Vista Previa Reescalado — {nombre}")
    win_prev.geometry("680x480")
    win_prev.resizable(True, True)
    win_prev.configure(bg=pal["bg"])

    frm_p = ttk.Frame(win_prev, padding="10")
    frm_p.pack(fill=tk.BOTH, expand=True)

    var_info_prev = tk.StringVar(value=f"Iniciando reescalado a {etiq_res}... (Vista previa cada 30s)")
    ttk.Label(frm_p, textvariable=var_info_prev, font=("Segoe UI", 9, "bold")).pack(anchor="w", pady=(0, 6))

    lbl_img = tk.Label(frm_p, text="Esperando primeros fotogramas...", bg="#111111", fg="#cccccc", font=("Segoe UI", 10))
    lbl_img.pack(fill=tk.BOTH, expand=True, pady=(0, 8))

    def _refrescar_vista_previa():
        if cancel_ev.is_set() or not win_prev.winfo_exists():
            return
        d_out = estado_prev.get("dir_out")
        tot_f = estado_prev.get("total_frames", 0)
        if d_out and os.path.isdir(d_out):
            try:
                archivos = sorted([fn for fn in os.listdir(d_out) if fn.lower().endswith((".png", ".jpg"))])
                n_hechos = len(archivos)
                if tot_f > 0:
                    pct = min(100, int((n_hechos * 100) / tot_f))
                    var_info_prev.set(f"{estado_prev['fase']} — Fotograma {n_hechos} / {tot_f} ({pct}%) — Actualiza cada 30s")
                else:
                    var_info_prev.set(f"{estado_prev['fase']} — {n_hechos} fotogramas procesados")

                if len(archivos) >= 2:
                    ruta_f = os.path.join(d_out, archivos[-2])
                    im = Image.open(ruta_f)
                    im.thumbnail((640, 360), Image.Resampling.BILINEAR)
                    tk_im = ImageTk.PhotoImage(im)
                    lbl_img.config(image=tk_im, text="")
                    lbl_img.image = tk_im
            except Exception:
                pass
        else:
            var_info_prev.set(estado_prev["fase"])

        if not cancel_ev.is_set() and win_prev.winfo_exists():
            win_prev.after(30000, _refrescar_vista_previa)

    def _cancelar_proceso():
        if cancel_ev.is_set():
            return
        cancel_ev.set()
        var_info_prev.set("🛑 Cancelando proceso y limpiando temporales...")
        p = proc_activo[0]
        if p is not None:
            try:
                p.terminate()
                p.kill()
            except Exception:
                pass

    win_prev.protocol("WM_DELETE_WINDOW", _cancelar_proceso)
    def _guardar_clip_muestra():
        if cancel_ev.is_set():
            return
        btn_muestra.config(state=tk.DISABLED, text="⏳ Generando clip...")
        muestra_out = f"{base}_{etiq_res}{etiq_ia}_MUESTRA.mkv"

        def _wrk_clip():
            tmp_clip_dir = None
            try:
                d_out = estado_prev.get("dir_out")
                fps_s = estado_prev.get("fps_str", "24000/1001")
                if d_out and os.path.isdir(d_out):
                    archivos = sorted([fn for fn in os.listdir(d_out) if fn.lower().endswith(".png")])
                    # Usar hasta el penúltimo fotograma ya escrito en disco
                    listos = archivos[:-1] if len(archivos) > 1 else archivos
                    if len(listos) < 12:
                        app.root.after(0, lambda: messagebox.showinfo("Aún pocos fotogramas", "Espera unos segundos más a que haya al menos 12 fotogramas procesados."))
                        return
                    tmp_clip_dir = tempfile.mkdtemp(prefix="clip_ia_")
                    for idx_c, fn in enumerate(listos, start=1):
                        shutil.copy2(os.path.join(d_out, fn), os.path.join(tmp_clip_dir, f"c_{idx_c:08d}.png"))

                    num_f, den_f = (fps_s.split("/") + ["1"])[:2]
                    fps_val = float(num_f) / max(1.0, float(den_f))
                    dur_clip = len(listos) / max(1.0, fps_val)

                    cmd_c = [
                        "ffmpeg", "-y", "-v", "error",
                        "-framerate", fps_s, "-i", os.path.join(tmp_clip_dir, "c_%08d.png"),
                        "-i", ruta_video,
                        "-map", "0:v:0", "-map", "1:a?", "-t", f"{dur_clip:.2f}",
                        "-vf", f"scale=-2:{alto_obj}:flags=lanczos",
                        "-c:v", "libx264", "-crf", "17", "-preset", "veryfast", "-pix_fmt", "yuv420p",
                        "-c:a", "copy", muestra_out
                    ]
                else:
                    # En modo FFmpeg rápido, generar clip de 15 segundos al instante
                    vf_c = f"scale=-2:{alto_obj}:flags=lanczos,unsharp=5:5:0.8:3:3:0.4"
                    cmd_c = [
                        "ffmpeg", "-y", "-v", "error", "-i", ruta_video, "-t", "15",
                        "-map", "0:v:0", "-map", "0:a?",
                        "-vf", vf_c, "-c:v", "libx264", "-crf", "18", "-preset", "veryfast", "-pix_fmt", "yuv420p",
                        "-c:a", "copy", muestra_out
                    ]

                rc_c = subprocess.run(cmd_c, capture_output=True, text=True, timeout=60, creationflags=subprocess_flags())
                if rc_c.returncode == 0 and os.path.exists(muestra_out):
                    def _preg_abrir():
                        if messagebox.askyesno("Clip de muestra guardado", f"Muestra guardada en:\n{censurar_ruta(muestra_out)}\n\n¿Quieres abrirla ahora para ver cómo va quedando?"):
                            if sys.platform.startswith("win"):
                                os.startfile(muestra_out)
                            elif sys.platform == "darwin":
                                subprocess.Popen(["open", muestra_out])
                            else:
                                subprocess.Popen(["xdg-open", muestra_out])
                    app.root.after(0, _preg_abrir)
                else:
                    err_c = (rc_c.stderr or "No se pudo crear el clip")[:200]
                    app.root.after(0, lambda e=err_c: messagebox.showerror("Error generando muestra", e))
            except Exception as ex_c:
                app.root.after(0, lambda e=str(ex_c): messagebox.showerror("Error generando muestra", e))
            finally:
                if tmp_clip_dir and os.path.exists(tmp_clip_dir):
                    shutil.rmtree(tmp_clip_dir, ignore_errors=True)
                app.root.after(0, lambda: (btn_muestra.config(state=tk.NORMAL, text="💾 Guardar muestra ahora (ver clip)") if win_prev.winfo_exists() else None))

        threading.Thread(target=_wrk_clip, daemon=True).start()

    bar_p = ttk.Frame(frm_p)
    bar_p.pack(fill=tk.X)
    ttk.Button(bar_p, text="🔄 Actualizar vista previa ahora", command=_refrescar_vista_previa).pack(side=tk.LEFT, padx=(0, 6))
    btn_muestra = ttk.Button(bar_p, text="💾 Guardar muestra (disponible en 30s)", command=_guardar_clip_muestra, state=tk.DISABLED)
    btn_muestra.pack(side=tk.LEFT, padx=(0, 6))
    ttk.Button(bar_p, text="🛑 Cancelar reescalado", command=_cancelar_proceso).pack(side=tk.RIGHT)

    def _habilitar_btn_muestra():
        if not cancel_ev.is_set() and win_prev.winfo_exists():
            btn_muestra.config(state=tk.NORMAL, text="💾 Guardar muestra ahora (ver clip)")

    win_prev.after(30000, _habilitar_btn_muestra)
    win_prev.after(3000, _refrescar_vista_previa)

    def _ejecutar_cancellable(cmd, cwd=None):
        p = subprocess.Popen(cmd, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace", creationflags=subprocess_flags())
        proc_activo[0] = p
        out, err = p.communicate()
        proc_activo[0] = None
        return p.returncode, out, err

    def _worker():
        tmp_dir = None
        try:
            rp = subprocess.run(
                ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height,r_frame_rate,nb_frames", "-of", "json", ruta_video],
                capture_output=True, text=True, timeout=15, creationflags=subprocess_flags()
            )
            st_v = (json.loads(rp.stdout or "{}").get("streams") or [{}])[0]
            fps_str = st_v.get("r_frame_rate", "24000/1001")
            estado_prev["fps_str"] = fps_str
            try:
                estado_prev["total_frames"] = int(st_v.get("nb_frames", 0) or 0)
            except Exception:
                estado_prev["total_frames"] = 0

            if modo == "ffmpeg":
                estado_prev["fase"] = f"Reescalando con FFmpeg Lanczos + Nitidez a {etiq_res}..."
                app.root.after(0, lambda: lbl_img.config(text="Modo rápido FFmpeg en curso.\nPulsa 'Cancelar reescalado' si deseas detenerlo."))
                vf = f"scale=-2:{alto_obj}:flags=lanczos,unsharp=5:5:0.8:3:3:0.4"
                cmd = [
                    "ffmpeg", "-y", "-v", "error", "-i", ruta_video,
                    "-map", "0:v:0", "-map", "0:a?", "-map", "0:s?", "-map", "0:t?",
                    "-map_metadata", "0", "-map_chapters", "0",
                    "-vf", vf, "-c:v", "libx264", "-crf", "18", "-preset", "medium", "-pix_fmt", "yuv420p",
                    "-c:a", "copy", "-c:s", "copy", salida
                ]
                rc, _, err = _ejecutar_cancellable(cmd)
                if cancel_ev.is_set():
                    if os.path.exists(salida):
                        try: os.remove(salida)
                        except Exception: pass
                    app.root.after(0, lambda: (win_prev.destroy() if win_prev.winfo_exists() else None))
                    app.actualizar_estado_ui("🛑 Reescalado cancelado por el usuario.")
                    return

                app.root.after(0, lambda: (win_prev.destroy() if win_prev.winfo_exists() else None))
                if rc == 0 and os.path.exists(salida):
                    app.actualizar_estado_ui(f"✅ Vídeo reescalado: {os.path.basename(salida)}")
                    app.root.after(0, lambda s=salida: messagebox.showinfo("Reescalado Completado", f"Archivo creado conservando audios, subtítulos y capítulos:\n{censurar_ruta(s)}"))
                else:
                    app.root.after(0, lambda e=(err or "Error FFmpeg")[:300]: messagebox.showerror("Error FFmpeg", e))
                return

            estado_prev["fase"] = "Verificando motor IA Real-ESRGAN..."
            exe_ia = _buscar_o_instalar_realesrgan(app)
            if not exe_ia or cancel_ev.is_set():
                app.root.after(0, lambda: (win_prev.destroy() if win_prev.winfo_exists() else None))
                if not cancel_ev.is_set():
                    app.root.after(0, lambda: messagebox.showwarning("Motor IA no disponible", "No se instaló Real-ESRGAN Vulkan."))
                return

            modelo = "realesrgan-x4plus-anime" if modo == "ia_anime" else "realesrgan-x4plus"
            tmp_dir = tempfile.mkdtemp(prefix="auditor_ia_")
            dir_in = os.path.join(tmp_dir, "in")
            dir_out = os.path.join(tmp_dir, "out")
            os.makedirs(dir_in, exist_ok=True)
            os.makedirs(dir_out, exist_ok=True)

            estado_prev["fase"] = "[1/3] Extrayendo fotogramas del vídeo..."
            rc1, _, err1 = _ejecutar_cancellable(["ffmpeg", "-y", "-v", "error", "-i", ruta_video, "-qscale:v", "2", os.path.join(dir_in, "frame_%08d.jpg")])
            if cancel_ev.is_set():
                app.root.after(0, lambda: (win_prev.destroy() if win_prev.winfo_exists() else None))
                app.actualizar_estado_ui("🛑 Reescalado IA cancelado por el usuario.")
                return
            if rc1 != 0:
                raise RuntimeError(f"Fallo extrayendo fotogramas: {(err1 or '')[:200]}")

            if estado_prev["total_frames"] <= 0:
                estado_prev["total_frames"] = len(os.listdir(dir_in))

            estado_prev["fase"] = f"[2/3] Reescalando por GPU Vulkan ({modelo})"
            estado_prev["dir_out"] = dir_out
            app.root.after(5000, _refrescar_vista_previa)

            rc2, out2, err2 = _ejecutar_cancellable([exe_ia, "-i", dir_in, "-o", dir_out, "-n", modelo, "-s", "4", "-t", "400", "-f", "png"], cwd=os.path.dirname(exe_ia))
            if cancel_ev.is_set():
                app.root.after(0, lambda: (win_prev.destroy() if win_prev.winfo_exists() else None))
                app.actualizar_estado_ui("🛑 Reescalado IA cancelado por el usuario.")
                return
            if rc2 != 0:
                raise RuntimeError(f"Error en Real-ESRGAN: {(err2 or out2 or '')[:250]}")

            estado_prev["fase"] = f"[3/3] Ensamblando vídeo final a {etiq_res} con audios y subtítulos..."
            estado_prev["dir_out"] = None
            cmd_fin = [
                "ffmpeg", "-y", "-v", "error",
                "-framerate", fps_str, "-i", os.path.join(dir_out, "frame_%08d.png"),
                "-i", ruta_video,
                "-map", "0:v:0", "-map", "1:a?", "-map", "1:s?", "-map", "1:t?",
                "-map_metadata", "1", "-map_chapters", "1",
                "-vf", f"scale=-2:{alto_obj}:flags=lanczos",
                "-c:v", "libx264", "-crf", "17", "-preset", "medium", "-pix_fmt", "yuv420p",
                "-c:a", "copy", "-c:s", "copy", salida
            ]
            rc3, _, err3 = _ejecutar_cancellable(cmd_fin)
            if cancel_ev.is_set():
                if os.path.exists(salida):
                    try: os.remove(salida)
                    except Exception: pass
                app.root.after(0, lambda: (win_prev.destroy() if win_prev.winfo_exists() else None))
                app.actualizar_estado_ui("🛑 Reescalado IA cancelado por el usuario.")
                return

            app.root.after(0, lambda: (win_prev.destroy() if win_prev.winfo_exists() else None))
            if rc3 == 0 and os.path.exists(salida):
                app.actualizar_estado_ui(f"✅ Vídeo reescalado por IA: {os.path.basename(salida)}")
                app.root.after(0, lambda s=salida: messagebox.showinfo("Reescalado IA Completado", f"Vídeo reescalado por IA creado:\n{censurar_ruta(s)}"))
            else:
                app.root.after(0, lambda e=(err3 or "Error ensamblando vídeo")[:300]: messagebox.showerror("Error ensamblando vídeo", e))
        except Exception as ex:
            app.root.after(0, lambda: (win_prev.destroy() if win_prev.winfo_exists() else None))
            if not cancel_ev.is_set():
                app.root.after(0, lambda e=str(ex): messagebox.showerror("Error en reescalado", e))
        finally:
            if tmp_dir and os.path.exists(tmp_dir):
                shutil.rmtree(tmp_dir, ignore_errors=True)

    threading.Thread(target=_worker, daemon=True).start()
