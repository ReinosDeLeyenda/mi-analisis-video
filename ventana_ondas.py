import os
from PIL import Image
import tkinter as tk
from tkinter import ttk
from PIL import ImageTk
from config_db import censurar_ruta
from ui_tema import obtener_paleta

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

        estado_vista["fn_redib"] = _redibujar_todas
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
