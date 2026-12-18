from tkinter import messagebox
from ui_overlay import recargar_tabla
from tkinter import simpledialog
from ventana_ondas import abrir_ventana_ondas
import json, os, re, subprocess, threading, tkinter as tk
from tkinter import ttk
from PIL import Image, ImageTk
from config_db import censurar_ruta
from ui_tema import obtener_paleta
from motor_ffmpeg import subprocess_flags


def abrir_ventana_diagnostico(root, ruta):
    from config_db import fmt_hms
    from motor_ffmpeg import obtener_duracion_stream
    from ui_tema import obtener_paleta
    oscuro = str(root.cget("bg")) == "#1e1e1e"
    pal = obtener_paleta(oscuro)

    win = tk.Toplevel(root)
    win.title(f"🔍 Análisis Profundo - {os.path.basename(ruta)}")
    win.geometry("840x540")
    win.configure(bg=pal["bg"])

    top_f = ttk.Frame(win, padding="8")
    top_f.pack(fill=tk.X)
    ttk.Label(top_f, text=f"Archivo: {os.path.basename(ruta)}", font=("Segoe UI", 9, "bold")).pack(anchor="w")
    ttk.Label(top_f, text=f"Ruta: {censurar_ruta(ruta)}", font=("Segoe UI", 8)).pack(anchor="w")

    pb = ttk.Progressbar(win, mode="indeterminate")
    pb.pack(fill=tk.X, padx=8, pady=(0, 6))
    pb.start(15)

    txt_frame = ttk.Frame(win, padding="8")
    txt_frame.pack(fill=tk.BOTH, expand=True)

    txt = tk.Text(txt_frame, wrap=tk.WORD, font=("Consolas", 9), bg=pal["panel"], fg=pal["fg"], insertbackground=pal["fg"])
    scroll = ttk.Scrollbar(txt_frame, orient=tk.VERTICAL, command=txt.yview)
    txt.configure(yscrollcommand=scroll.set)
    txt.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
    scroll.pack(side=tk.RIGHT, fill=tk.Y)

    txt.insert(tk.END, "Ejecutando decodificación completa de principio a fin (100%) con FFmpeg...\nPor favor espera unos segundos...\n\n")

    btn_f = ttk.Frame(win, padding="8")
    btn_f.pack(fill=tk.X)
    ttk.Button(btn_f, text="📋 Copiar informe", command=lambda: (root.clipboard_clear(), root.clipboard_append(txt.get("1.0", tk.END)))).pack(side=tk.RIGHT)

    def _worker():
        res_p = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=format_name,duration,bit_rate:stream=index,codec_type,codec_name,width,height,r_frame_rate,channels,sample_rate,duration:stream_tags=language,title,DURATION", "-of", "json", ruta], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30, creationflags=subprocess_flags())
        info_json = json.loads(res_p.stdout or "{}")

        res_f = subprocess.run(["ffmpeg", "-v", "warning", "-stats", "-stats_period", "0.5", "-i", ruta, "-f", "null", "-"], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=600, creationflags=subprocess_flags())

        ultimo_t, eventos = 0.0, list()
        for linea in (res_f.stderr or "").splitlines():
            m_t = re.search(r"time=(\d+):(\d+):(\d+\.\d+)", linea)
            if m_t:
                ultimo_t = int(m_t.group(1))*3600 + int(m_t.group(2))*60 + float(m_t.group(3))
            elif linea.strip() and not linea.startswith("frame=") and not linea.startswith("size=") and "Discarding stream metadata" not in linea:
                eventos.append((ultimo_t, f"[{fmt_hms(ultimo_t)}] {linea.strip()}"))

        fmt = info_json.get("format", {})
        dur_tot = float(fmt.get("duration", 0))
        lineas_out = [
            f"Archivo: {os.path.basename(ruta)}",
            f"Ruta: {censurar_ruta(ruta)}",
            "",
            "=== RESUMEN DEL DIAGNÓSTICO ===",
            f"Contenedor: {fmt.get('format_name', 'N/A')} | Duración: {fmt_hms(dur_tot)} | Bitrate: {int(int(fmt.get('bit_rate', 0))/1000)} kbps"
        ]

        desfases = list()
        for s in info_json.get("streams", list()):
            idx = s.get("index")
            ctype = s.get("codec_type", "").upper()
            cname = s.get("codec_name", "")
            tags = s.get("tags", {})
            lang = tags.get("language", "")
            dur_s = obtener_duracion_stream(s)
            if ctype == "VIDEO":
                lineas_out.append(f"  Stream #{idx} [VIDEO]: {cname} {s.get('width')}x{s.get('height')} @ {s.get('r_frame_rate')} fps | Duración: {fmt_hms(dur_s) if dur_s > 0 else 'N/A'}")
                if dur_s > 10 and (dur_tot - dur_s) > 10:
                    desfases.append(f"Stream #{idx} [VIDEO] dura {fmt_hms(dur_s)}, pero el contenedor dura {fmt_hms(dur_tot)} (estirado por otra pista).")
            elif ctype == "AUDIO":
                lineas_out.append(f"  Stream #{idx} [AUDIO {lang}]: {cname} ({s.get('channels')} ch, {s.get('sample_rate')} Hz) | Tag DURATION: {tags.get('DURATION', 'N/A')}")
                if dur_s > 10 and (dur_tot - dur_s) > 10:
                    desfases.append(f"Stream #{idx} [AUDIO {lang}] incompleto: dura {fmt_hms(dur_s)} frente a {fmt_hms(dur_tot)} del contenedor.")

        lineas_out.append("")
        if not eventos and not desfases:
            lineas_out.append("✅ RESULTADO: 0 errores ni desfases de duración en toda la decodificación. El archivo está 100% sano.")
        else:
            if desfases:
                lineas_out.append("⚠️ DESFASES DE DURACIÓN DETECTADOS:")
                for d_msg in desfases:
                    lineas_out.append(f"  • {d_msg}")
                lineas_out.append("")
            if eventos:
                t_min, t_max = min(e[0] for e in eventos), max(e[0] for e in eventos)
                span = t_max - t_min
                lineas_out.extend([
                    f"⚠️ TOTAL DE AVISOS DE DECODIFICACIÓN: {len(eventos)}",
                    f"⏱️ RANGO TEMPORAL AFECTADO: Desde {fmt_hms(t_min)} hasta {fmt_hms(t_max)} (tramo: {span:.1f}s)",
                    "💡 DIAGNÓSTICO: Fallo puntual aislado (< 2 segundos)." if (span <= 2.0 or len(eventos) <= 10) else "💡 DIAGNÓSTICO: Errores recurrentes o prolongados a lo largo del archivo.",
                    "\n=== DETALLE CRONOLÓGICO ==="
                ])
                lineas_out.extend([txt_ev for _, txt_ev in eventos[:200]])
                if len(eventos) > 200:
                    lineas_out.append(f"... y {len(eventos) - 200} líneas más.")

        reporte_final = "\n".join(lineas_out)

        def _mostrar():
            if not win.winfo_exists():
                return
            pb.stop()
            pb.pack_forget()
            txt.delete("1.0", tk.END)
            txt.insert(tk.END, reporte_final)

        root.after(0, _mostrar)

    threading.Thread(target=_worker, daemon=True).start()
def abrir_ventana_archivos_ignorados(app):
    oscuro = bool(getattr(app, "var_modo_oscuro", None) and app.var_modo_oscuro.get())
    pal = obtener_paleta(oscuro)

    win = tk.Toplevel(app.root)
    win.title("👁️ Archivos Individuales Ignorados")
    win.geometry("820x500")
    win.resizable(True, True)
    win.configure(bg=pal["bg"])

    frm = ttk.Frame(win, padding="12")
    frm.pack(fill=tk.BOTH, expand=True)

    # Barra superior con buscador en tiempo real y contador
    top_f = ttk.Frame(frm)
    top_f.pack(fill=tk.X, pady=(0, 8))
    lbl_cnt = ttk.Label(top_f, text="Cargando...", font=("Segoe UI", 9, "bold"))
    lbl_cnt.pack(side=tk.LEFT)

    var_filtro = tk.StringVar()
    ttk.Label(top_f, text="Filtrar:").pack(side=tk.RIGHT, padx=(6, 0))
    ent_f = ttk.Entry(top_f, textvariable=var_filtro, width=28)
    ent_f.pack(side=tk.RIGHT)

    # Listbox con scrollbars
    box_f = ttk.Frame(frm)
    box_f.pack(fill=tk.BOTH, expand=True)
    lb = tk.Listbox(box_f, selectmode=tk.EXTENDED, font=("Consolas", 9), bg=pal["panel"], fg=pal["fg"], selectbackground=pal["sel"], selectforeground="#ffffff", highlightbackground=pal["border"])
    sy = ttk.Scrollbar(box_f, orient=tk.VERTICAL, command=lb.yview)
    sx = ttk.Scrollbar(frm, orient=tk.HORIZONTAL, command=lb.xview)
    lb.configure(yscrollcommand=sy.set, xscrollcommand=sx.set)
    lb.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
    sy.pack(side=tk.RIGHT, fill=tk.Y)
    sx.pack(fill=tk.X, pady=(2, 8))

    rutas_todas = []
    rutas_visibles = []

    def _cargar_desde_db():
        nonlocal rutas_todas
        analizados = app.db.obtener_analizados()
        c_ign = [os.path.normcase(os.path.normpath(x)) for x in app.config.get("carpetas_ignoradas", [])]
        rutas_todas = sorted([
            r for r, v in analizados.items()
            if v[1] == "IGNORADO" and not any(
                os.path.normcase(os.path.normpath(r)) == d or os.path.normcase(os.path.normpath(r)).startswith(d + os.sep)
                for d in c_ign
            )
        ])
        _filtrar_lista()

    def _filtrar_lista(*args):
        nonlocal rutas_visibles
        q = var_filtro.get().strip().lower()
        rutas_visibles = [r for r in rutas_todas if not q or q in r.lower()]
        lb.delete(0, tk.END)
        for r in rutas_visibles:
            lb.insert(tk.END, r)
        lbl_cnt.config(text=f"Total ignorados: {len(rutas_todas)} (mostrando {len(rutas_visibles)})")

    var_filtro.trace_add("write", _filtrar_lista)

    def _restaurar_seleccionados():
        sel = lb.curselection()
        if not sel:
            return
        elegidas = [rutas_visibles[i] for i in sel]
        for r in elegidas:
            app.db.eliminar_registro(r)
        _cargar_desde_db()
        recargar_tabla(app)
        app.actualizar_estado_ui(f"✅ Restaurado(s) {len(elegidas)} archivo(s) ignorado(s) (se volverán a analizar).")

    def _restaurar_todos():
        if not rutas_todas:
            return
        if not messagebox.askyesno("Confirmar", f"¿Devolver los {len(rutas_todas)} archivos ignorados a la cola de análisis?"):
            return
        for r in rutas_todas:
            app.db.eliminar_registro(r)
        _cargar_desde_db()
        recargar_tabla(app)
        app.actualizar_estado_ui(f"✅ Restaurados todos los archivos ignorados ({len(rutas_todas)}).")

    btn_f = ttk.Frame(frm)
    btn_f.pack(fill=tk.X)
    ttk.Button(btn_f, text="🔄 Devolver seleccionados a análisis", command=_restaurar_seleccionados).pack(side=tk.LEFT, padx=(0, 6))
    ttk.Button(btn_f, text="♻️ Restaurar todos", command=_restaurar_todos).pack(side=tk.LEFT)
    ttk.Button(btn_f, text="Cerrar", command=win.destroy).pack(side=tk.RIGHT)

    _cargar_desde_db()
def abrir_ventana_configuracion(app):
    oscuro = bool(getattr(app, "var_modo_oscuro", None) and app.var_modo_oscuro.get())
    pal = obtener_paleta(oscuro)

    win = tk.Toplevel(app.root)
    win.title("Configuración del Auditor")
    win.geometry("620x420")
    win.resizable(False, False)
    win.configure(bg=pal["bg"])

    frm = ttk.Frame(win, padding="14")
    frm.pack(fill=tk.BOTH, expand=True)

    ttk.Label(frm, text="Muestreo (%):").grid(row=0, column=0, padx=4, pady=6, sticky="w")
    cb_pct = ttk.Combobox(frm, textvariable=app.var_porcentaje, width=8, state="readonly", values=("Fast", "10", "20", "30", "50", "100"))
    cb_pct.grid(row=0, column=1, padx=4, pady=6, sticky="w")

    ttk.Label(frm, text="Segs muestra:").grid(row=0, column=2, padx=4, pady=6, sticky="e")
    ttk.Spinbox(frm, from_=1, to=30, textvariable=app.var_segundos, width=6).grid(row=0, column=3, padx=4, pady=6, sticky="w")

    ttk.Label(frm, text="Hilos CPU:").grid(row=1, column=0, padx=4, pady=6, sticky="w")
    ttk.Spinbox(frm, from_=1, to=32, textvariable=app.var_hilos, width=6).grid(row=1, column=1, padx=4, pady=6, sticky="w")

    ttk.Label(frm, text="Aceleración GPU:").grid(row=1, column=2, padx=4, pady=6, sticky="e")
    ttk.Combobox(frm, textvariable=app.var_hwaccel, width=11, state="readonly", values=("auto", "d3d11va", "vulkan", "cuda", "vaapi", "videotoolbox", "none")).grid(row=1, column=3, padx=4, pady=6, sticky="w")

    ttk.Label(frm, text="Ignorar audio corto (<):").grid(row=2, column=0, columnspan=2, padx=4, pady=6, sticky="w")
    cb_aud = ttk.Combobox(frm, textvariable=app.var_umbral_audio, width=8, state="readonly", values=("0%", "5%", "10%", "15%", "20%"))
    cb_aud.grid(row=2, column=2, padx=4, pady=6, sticky="w")

    ttk.Label(frm, text="Comparación vocal (%):").grid(row=3, column=0, columnspan=2, padx=4, pady=6, sticky="w")
    cb_voc = ttk.Combobox(frm, textvariable=app.var_pct_vocal, width=8, state="readonly", values=("10%", "20%", "30%", "40%", "50%", "60%", "70%", "80%", "90%", "100%"))
    cb_voc.grid(row=3, column=2, padx=4, pady=6, sticky="w")

    ttk.Checkbutton(frm, text="Ignorar micro-errores imperceptibles (1 paquete/frame)", variable=app.var_ignorar_micro).grid(row=4, column=0, columnspan=5, padx=4, pady=6, sticky="w")
    ttk.Checkbutton(frm, text="Buscar actualizaciones automáticamente al iniciar", variable=app.var_auto_update).grid(row=5, column=0, columnspan=5, padx=4, pady=6, sticky="w")

    ttk.Label(frm, text="Directorios ignorados (doble clic para editar ruta):").grid(row=6, column=0, columnspan=5, padx=4, pady=(8, 2), sticky="w")
    lb_ign = tk.Listbox(frm, height=5, width=76, bg=pal["panel"], fg=pal["fg"], selectbackground=pal["sel"], selectforeground="#ffffff", highlightbackground=pal["border"])
    lb_ign.grid(row=7, column=0, columnspan=5, padx=4, pady=2, sticky="ew")

    analizados_cache = app.db.obtener_analizados()
    rutas_nc_cache = [os.path.normcase(os.path.normpath(r)) for r in analizados_cache.keys()]

    def _refrescar_dirs_ign():
        lb_ign.delete(0, tk.END)
        for d in app.config.get("carpetas_ignoradas", list()):
            d_nc = os.path.normcase(os.path.normpath(d))
            cnt_afectados = sum(1 for r_nc in rutas_nc_cache if r_nc == d_nc or r_nc.startswith(d_nc + os.sep))
            lb_ign.insert(tk.END, f"{d}  ({cnt_afectados} archivo{'s' if cnt_afectados != 1 else ''})")

    _refrescar_dirs_ign()

    def _editar_dir_ign(ev=None):
        sel = lb_ign.curselection()
        if not sel:
            return
        idx = sel[0]
        dirs_act = list(app.config.get("carpetas_ignoradas", list()))
        if idx >= len(dirs_act):
            return
        ruta_vieja = dirs_act[idx]
        ruta_nueva = simpledialog.askstring(
            "Editar directorio ignorado",
            "Modifica la ruta del directorio ignorado:",
            initialvalue=ruta_vieja,
            parent=win
        )
        if ruta_nueva and ruta_nueva.strip():
            dirs_act[idx] = os.path.normpath(ruta_nueva.strip())
            app.config["carpetas_ignoradas"] = dirs_act
            _refrescar_dirs_ign()

    lb_ign.bind("<Double-1>", _editar_dir_ign)

    def _quitar_dir_ign():
        sel = lb_ign.curselection()
        if not sel:
            return
        idx = sel[0]
        dirs_act = list(app.config.get("carpetas_ignoradas", list()))
        if idx < len(dirs_act):
            dirs_act.pop(idx)
            app.config["carpetas_ignoradas"] = dirs_act
            _refrescar_dirs_ign()

    def _guardar_y_cerrar():
        app.guardar_config_actual()
        recargar_tabla(app)
        win.destroy()

    btn_row = ttk.Frame(frm)
    btn_row.grid(row=8, column=0, columnspan=5, pady=(10, 0), sticky="ew")
    ttk.Button(btn_row, text="✏️ Editar ruta...", command=_editar_dir_ign).pack(side=tk.LEFT, padx=(0, 6))
    ttk.Button(btn_row, text="Quitar directorio", command=_quitar_dir_ign).pack(side=tk.LEFT, padx=(0, 6))
    ttk.Button(btn_row, text="👁️ Archivos ignorados...", command=lambda: abrir_ventana_archivos_ignorados(app)).pack(side=tk.LEFT, padx=(0, 6))
    ttk.Button(btn_row, text="✅ Guardar y Cerrar", command=_guardar_y_cerrar).pack(side=tk.RIGHT)
