import json, os, re, subprocess, threading, tkinter as tk
from tkinter import ttk
from PIL import Image, ImageTk
from config_db import censurar_ruta
from ui_tema import obtener_paleta
from motor_ffmpeg import subprocess_flags

def abrir_ventana_ondas(app, resultados_por_video, ancho_w):
    if not resultados_por_video: return
    oscuro = bool(getattr(app, "var_modo_oscuro", None) and app.var_modo_oscuro.get())
    pal = obtener_paleta(oscuro)
    win = tk.Toplevel(app.root)
    win.configure(bg=pal["bg"])
    win.title("Gráfica de Ondas (Rueda ratón: Zoom | Arrastrar: Mover | Doble clic: 1x)")
    win.geometry("1220x700")
    win.minsize(700, 450)
    notebook = ttk.Notebook(win)
    notebook.pack(fill=tk.BOTH, expand=True, padx=8, pady=8)

    for item_res in resultados_por_video:
        vid, nombre, duracion_seg, pistas_render, saltos_vid = item_res[:5]
        mapa_vid = item_res[5] if len(item_res) > 5 else None
        tab = ttk.Frame(notebook, padding="8")
        notebook.add(tab, text=nombre[:28])
        header_tab = ttk.Frame(tab)
        header_tab.pack(fill=tk.X, pady=(0, 6))
        ttk.Label(header_tab, text=f"Archivo: {censurar_ruta(vid)}", font=("Segoe UI", 9, "bold")).pack(side=tk.TOP, anchor="w", pady=(0, 4))
        if not pistas_render:
            ttk.Label(tab, text="⚠️ Este archivo no contiene pistas de audio.", foreground="red").pack(expand=True)
            continue

        estado_vista = {"zoom": 1.0, "offset_x": 0.0, "drag_x": 0, "canvases": list()}
        btn_bar = ttk.Frame(header_tab)
        btn_bar.pack(fill=tk.X)
        lbl_zoom = ttk.Label(btn_bar, text="Zoom: 1.0x", font=("Segoe UI", 8, "bold"), foreground="#1f77b4")
        lbl_zoom.pack(side=tk.LEFT, padx=(0, 8))

        def _reset_zoom(st=estado_vista, lbl=lbl_zoom):
            st["zoom"], st["offset_x"] = 1.0, 0.0
            lbl.config(text="Zoom: 1.0x")
            st['fn_redib'](st)

        ttk.Button(btn_bar, text="🔍 Resetear Zoom (1x)", command=_reset_zoom).pack(side=tk.LEFT, padx=(0, 6))
        durs_validas = [p["dur_pista"] for p in pistas_render if p["dur_pista"] > 0]
        if durs_validas and duracion_seg > 0 and max(durs_validas) < (duracion_seg - 10):
            fin_real = max(durs_validas)
            ttk.Button(btn_bar, text=f"✂️ Recortar vídeo sobrante en {int(fin_real//60)}:{int(fin_real%60):02d}", command=lambda v=vid: app.iniciar_recortar_video([v])).pack(side=tk.LEFT, padx=(0, 6))
        if len(pistas_render) >= 2:
            dur_p1, dur_p2 = pistas_render[0]["dur_pista"], pistas_render[1]["dur_pista"]
            if 0 < dur_p1 < (max(duracion_seg, dur_p2) - 3):
                ttk.Button(btn_bar, text=f"🩹 Rellenar Pista 1 desde {int(dur_p1//60)}:{int(dur_p1%60):02d} con Pista 2", command=lambda v=vid: app.iniciar_pegar_audio(v)).pack(side=tk.LEFT, padx=(0, 6))
            elif 0 < dur_p2 < (max(duracion_seg, dur_p1) - 3):
                ttk.Button(btn_bar, text=f"🩹 Rellenar Pista 2 desde {int(dur_p2//60)}:{int(dur_p2%60):02d} con Pista 1", command=lambda v=vid: app.iniciar_pegar_audio(v)).pack(side=tk.LEFT, padx=(0, 6))

        def _redibujar_todas(st, duracion_seg=duracion_seg, saltos_vid=saltos_vid):
            pass
        estado_vista['fn_redib'] = _redibujar_todas
        def _redibujar_todas(st, duracion_seg=duracion_seg, saltos_vid=saltos_vid):
            for item_c in st["canvases"]:
                canvas, pil_img, p = item_c["canvas"], item_c["pil_img"], item_c["pista"]
                alto_p = p["alto_pista"]
                w_disp = max(200, canvas.winfo_width() - 20)
                if w_disp <= 200: w_disp = max(200, win.winfo_width() - 50)
                zoom = st["zoom"]
                w_total = max(w_disp, int(w_disp * zoom))
                st["offset_x"] = max(0.0, min(st["offset_x"], max(0.0, float(w_total - w_disp))))
                off_x = st["offset_x"]
                canvas.delete("all")
                y_eje = alto_p + 8

                if item_c.get("es_video") and duracion_seg > 0:
                    segs = item_c.get("segmentos", [])
                    for t_ini, t_fin, activo in segs:
                        x1 = 10 + (t_ini / duracion_seg) * w_total - off_x
                        x2 = 10 + (t_fin / duracion_seg) * w_total - off_x
                        vis_x1 = max(10.0, x1)
                        vis_x2 = min(float(10 + w_disp), x2)
                        if vis_x2 > vis_x1:
                            color_seg = "#2ecc71" if activo else "#111111"
                            canvas.create_rectangle(vis_x1, 4, vis_x2, alto_p + 4, fill=color_seg, outline="")
                    # Leyenda discreta
                    canvas.create_text(16, 12, text="■ Vídeo activo", anchor="nw", fill="#ffffff", font=("Segoe UI", 7, "bold"))
                    canvas.create_text(105, 12, text="■ Negro / Sin vídeo", anchor="nw", fill="#bbbbbb", font=("Segoe UI", 7, "bold"))
                elif pil_img is not None:
                    ratio_pista = (p["dur_pista"] / duracion_seg) if (p["es_corta"] and duracion_seg > 0) else 1.0
                    w_onda_full = max(10, int(w_total * ratio_pista))
                    orig_w, orig_h = pil_img.size
                    vis_ini, vis_fin = max(0.0, off_x), min(float(w_onda_full), off_x + w_disp)
                    if vis_fin > vis_ini:
                        crop_x1 = int((vis_ini / w_onda_full) * orig_w)
                        crop_x2 = max(crop_x1 + 1, int((vis_fin / w_onda_full) * orig_w))
                        sub_pil = pil_img.crop((crop_x1, 0, min(orig_w, crop_x2), orig_h))
                        tk_img = ImageTk.PhotoImage(sub_pil.resize((max(1, int(vis_fin - vis_ini)), alto_p), Image.Resampling.BILINEAR))
                        item_c["tk_ref"] = tk_img
                        canvas.create_image(10 + int(vis_ini - off_x), 4, anchor="nw", image=tk_img)

                canvas.create_line(10, y_eje, 10 + w_disp, y_eje, fill=pal["border"], width=1.5)
                if duracion_seg > 0:
                    if p["es_corta"]:
                        x_corte = 10 + (p["dur_pista"] / duracion_seg) * w_total - off_x
                        if 10 <= x_corte <= 10 + w_disp:
                            canvas.create_line(x_corte, 4, x_corte, y_eje, fill="red", width=2)
                            canvas.create_text(x_corte + 4, 14, text=f"FIN AUDIO ({int(p['dur_pista']//60)}:{int(p['dur_pista']%60):02d})", anchor="nw", fill="red", font=("Segoe UI", 8, "bold"))
                    if p["a_idx"] == 0:
                        for t_ini, t_fin, diff in saltos_vid:
                            x_s = 10 + (t_ini / duracion_seg) * w_total - off_x
                            if 10 <= x_s <= 10 + w_disp:
                                canvas.create_line(x_s, 4, x_s, y_eje, fill="#ff8c00", width=2, dash=(4, 2))
                                canvas.create_text(x_s + 4, 28, text=f"SALTO {int(t_ini//60)}:{int(t_ini%60):02d}->{int(t_fin//60)}:{int(t_fin%60):02d}", anchor="nw", fill="#d96b00", font=("Segoe UI", 8, "bold"))
                    for t_err in p["tiempos_fallo"]:
                        x_err = 10 + (t_err / duracion_seg) * w_total - off_x
                        if 10 <= x_err <= 10 + w_disp: canvas.create_line(x_err, 4, x_err, y_eje, fill="red", width=2)

                    seg_vis = duracion_seg / zoom
                    paso_seg = 5 if seg_vis <= 90 else (15 if seg_vis <= 300 else (60 if seg_vis <= 900 else (120 if seg_vis <= 2700 else 300)))
                    t_curr = int(((off_x / w_total) * duracion_seg) // paso_seg) * paso_seg
                    t_fin_vis = ((off_x + w_disp) / w_total) * duracion_seg
                    while t_curr <= t_fin_vis:
                        x_tick = 10 + (t_curr / duracion_seg) * w_total - off_x
                        if 10 <= x_tick <= 10 + w_disp - 35:
                            canvas.create_line(x_tick, y_eje, x_tick, y_eje + 7, fill=pal["fg"], width=1.5)
                            mm, ss = divmod(int(t_curr), 60)
                            canvas.create_text(x_tick, y_eje + 16, text=f"{mm}m" if paso_seg >= 60 else f"{mm}:{ss:02d}", font=("Segoe UI", 8, "bold"), fill=pal["fg"])
                        t_curr += paso_seg
                    x_fin_tot = 10 + w_total - off_x
                    if 10 <= x_fin_tot <= 10 + w_disp + 2:
                        min_f, seg_f = divmod(int(duracion_seg), 60)
                        canvas.create_line(min(10 + w_disp, x_fin_tot), y_eje, min(10 + w_disp, x_fin_tot), y_eje + 7, fill="#b22222", width=1.5)
                        canvas.create_text(min(10 + w_disp, x_fin_tot), y_eje + 16, text=f"{min_f}:{seg_f:02d}", font=("Segoe UI", 8, "bold"), fill="#b22222", anchor="e")

        def _al_rueda_raton(event, st=estado_vista, lbl=lbl_zoom, fn_redib=_redibujar_todas):
            w_disp = max(200, event.widget.winfo_width() - 20)
            mouse_x = max(0.0, min(float(w_disp), float(event.x - 10)))
            zoom_ant = st["zoom"]
            zoom_nuevo = max(1.0, min(30.0, zoom_ant * (1.35 if event.delta > 0 else (1.0 / 1.35))))
            if abs(zoom_nuevo - zoom_ant) < 0.01: return
            st["offset_x"] = ((st["offset_x"] + mouse_x) / (w_disp * zoom_ant)) * (w_disp * zoom_nuevo) - mouse_x
            st["zoom"] = zoom_nuevo
            lbl.config(text=f"Zoom: {zoom_nuevo:.1f}x")
            st['fn_redib'](st)

        def _al_clic_arrastre(event, st=estado_vista): st["drag_x"] = event.x
        def _al_mover_arrastre(event, st=estado_vista, fn_redib=_redibujar_todas):
            if st["zoom"] <= 1.0: return
            st["offset_x"] -= (event.x - st["drag_x"])
            st["drag_x"] = event.x
            st['fn_redib'](st)

        if mapa_vid:
            ttk.Label(tab, text=f"Pista Vídeo #1 [{mapa_vid['etiqueta']}] (Verde = Vídeo | Negro = Negro/Vacío):", font=("Segoe UI", 8, "bold")).pack(anchor="w", pady=(2, 0))
            canvas_v = tk.Canvas(tab, height=58, bg="#252526" if oscuro else "#f0f0f0", highlightthickness=0, cursor="sb_h_double_arrow")
            canvas_v.pack(fill=tk.X, expand=False, pady=(0, 6))
            canvas_v.bind("<Enter>", lambda e: e.widget.focus_set())
            canvas_v.bind("<MouseWheel>", _al_rueda_raton)
            canvas_v.bind("<ButtonPress-1>", _al_clic_arrastre)
            canvas_v.bind("<B1-Motion>", _al_mover_arrastre)
            canvas_v.bind("<Double-Button-1>", lambda e, st=estado_vista, lbl=lbl_zoom: _reset_zoom(st, lbl))
            canvas_v.bind("<Configure>", lambda e, st=estado_vista: st['fn_redib'](st))
            p_vid_dummy = {"alto_pista": 24, "es_corta": False, "dur_pista": duracion_seg, "a_idx": -1, "tiempos_fallo": []}
            estado_vista["canvases"].append({"canvas": canvas_v, "pil_img": None, "pista": p_vid_dummy, "tk_ref": None, "es_video": True, "segmentos": mapa_vid["segmentos"]})

        for p in pistas_render:
            a_idx, alto_pista = p["a_idx"], p["alto_pista"]
            ttk.Label(tab, text=f"Pista Audio #{a_idx + 1} [{p['idioma']} - {p['codec']}]:", font=("Segoe UI", 8, "bold")).pack(anchor="w", pady=(4, 0))
            if p["img_path"] and os.path.exists(p["img_path"]):
                pil_img = Image.open(p["img_path"]).convert("RGBA")
                canvas = tk.Canvas(tab, height=alto_pista + 38, bg="#252526" if oscuro else "#f0f0f0", highlightthickness=0, cursor="sb_h_double_arrow")
                canvas.pack(fill=tk.X, expand=False, pady=(0, 4))
                canvas.bind("<Enter>", lambda e: e.widget.focus_set())
                canvas.bind("<MouseWheel>", _al_rueda_raton)
                canvas.bind("<ButtonPress-1>", _al_clic_arrastre)
                canvas.bind("<B1-Motion>", _al_mover_arrastre)
                canvas.bind("<Double-Button-1>", lambda e, st=estado_vista, lbl=lbl_zoom: _reset_zoom(st, lbl))
                canvas.bind("<Configure>", lambda e, st=estado_vista: st['fn_redib'](st))
                estado_vista["canvases"].append({"canvas": canvas, "pil_img": pil_img, "pista": p, "tk_ref": None})
            else:
                ttk.Label(tab, text=f"❌ Pista Audio #{a_idx + 1} [{p['idioma']}] corrupta o ilegible.", foreground="red").pack(anchor="w")

        tab.bind("<Configure>", lambda e, st=estado_vista: st['fn_redib'](st))
        win.after(80, lambda st=estado_vista: st['fn_redib'](st))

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
def abrir_ventana_configuracion(app):
    from ui_overlay import ToolTip, recargar_tabla
    from ui_tema import obtener_paleta
    oscuro = bool(app.var_modo_oscuro.get())
    pal = obtener_paleta(oscuro)

    win = tk.Toplevel(app.root)
    win.title("⚙️ Configuración del Auditor")
    win.geometry("490x430")
    win.resizable(False, False)
    win.configure(bg=pal["bg"])
    win.transient(app.root)
    win.grab_set()

    frm = ttk.Frame(win, padding="14")
    frm.pack(fill=tk.BOTH, expand=True)

    ttk.Label(frm, text="Muestreo (%):").grid(row=0, column=0, padx=4, pady=6, sticky="w")
    cb_pct = ttk.Combobox(frm, textvariable=app.var_porcentaje, width=8, state="readonly", values=("Fast", "0", "5", "10", "20", "25", "50", "100"))
    cb_pct.grid(row=0, column=1, padx=4, pady=6, sticky="w")
    ToolTip(cb_pct, "Modos de muestreo:\n• Fast: Cabecera, duración de pistas, inicio (0%) y final (98%).\n• 0%: Solo cabecera y duración (sin decodificar).\n• 5% - 50%: Salta cada X% del vídeo.\n• 100%: Decodifica el vídeo completo.")

    ttk.Label(frm, text="Segs muestra:").grid(row=0, column=2, padx=4, pady=6, sticky="w")
    ttk.Spinbox(frm, from_=1, to=30, textvariable=app.var_segundos, width=6).grid(row=0, column=3, padx=4, pady=6, sticky="w")

    ttk.Label(frm, text="Hilos CPU:").grid(row=1, column=0, padx=4, pady=6, sticky="w")
    ttk.Spinbox(frm, from_=1, to=32, textvariable=app.var_hilos, width=8).grid(row=1, column=1, padx=4, pady=6, sticky="w")

    ttk.Label(frm, text="Aceleración GPU:").grid(row=1, column=2, padx=4, pady=6, sticky="w")
    ttk.Combobox(frm, textvariable=app.var_hwaccel, width=11, state="readonly", values=("auto", "d3d11va", "vulkan", "cuda", "vaapi", "videotoolbox", "none")).grid(row=1, column=3, padx=4, pady=6, sticky="w")

    ttk.Label(frm, text="Ignorar audio corto (<):").grid(row=2, column=0, columnspan=2, padx=4, pady=6, sticky="w")
    cb_aud = ttk.Combobox(frm, textvariable=app.var_umbral_audio, width=8, state="readonly", values=("0%", "5%", "10%", "15%", "20%"))
    cb_aud.grid(row=2, column=2, padx=4, pady=6, sticky="w")
    ttk.Label(frm, text="Muestras vocales:").grid(row=2, column=3, padx=4, pady=6, sticky="e")
    ttk.Spinbox(frm, from_=2, to=15, textvariable=app.var_muestras_vocales, width=5).grid(row=2, column=4, padx=4, pady=6, sticky="w")

    ttk.Checkbutton(frm, text="Ignorar micro-errores imperceptibles (1 paquete/frame)", variable=app.var_ignorar_micro).grid(row=3, column=0, columnspan=4, padx=4, pady=6, sticky="w")
    ttk.Checkbutton(frm, text="Buscar actualizaciones automáticamente al iniciar", variable=app.var_auto_update).grid(row=4, column=0, columnspan=4, padx=4, pady=6, sticky="w")

    ttk.Label(frm, text="Directorios ignorados:").grid(row=5, column=0, columnspan=4, padx=4, pady=(8, 2), sticky="w")
    lb_ign = tk.Listbox(frm, height=5, bg=pal["panel"], fg=pal["fg"], selectbackground=pal["sel"], selectforeground="#ffffff", highlightbackground=pal["border"])
    lb_ign.grid(row=6, column=0, columnspan=4, padx=4, pady=2, sticky="ew")
    for d in app.config.get("carpetas_ignoradas", list()):
        lb_ign.insert(tk.END, d)

    def _quitar_dir_ign():
        sel = lb_ign.curselection()
        if not sel: return
        idx = sel[0]
        val = lb_ign.get(idx)
        lb_ign.delete(idx)
        app.config["carpetas_ignoradas"] = [x for x in app.config.get("carpetas_ignoradas", list()) if x != val]

    def _guardar_y_cerrar():
        app.guardar_config_actual()
        recargar_tabla(app)
        win.destroy()

    btn_row = ttk.Frame(frm)
    btn_row.grid(row=7, column=0, columnspan=4, pady=(10, 0), sticky="ew")
    ttk.Button(btn_row, text="Quitar directorio seleccionado", command=_quitar_dir_ign).pack(side=tk.LEFT)
    ttk.Button(btn_row, text="✅ Guardar y Cerrar", command=_guardar_y_cerrar).pack(side=tk.RIGHT)