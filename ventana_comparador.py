from ventana_trasplante import abrir_dialogo_trasplante_completo
from utilidades_reparacion import _validar_y_reemplazar_con_bak
import json
import os
import subprocess
import threading
import tkinter as tk
from tkinter import messagebox, ttk
from PIL import Image, ImageTk
from config_db import censurar_ruta, fmt_hms, formatear_tamano
from motor_ffmpeg import comparar_voces_dos_videos, obtener_duracion_stream, preparar_datos_ondas, subprocess_flags
from ui_overlay import actualizar_overlay, mostrar_overlay, ocultar_overlay
from ui_tema import obtener_paleta

def _inspeccionar_video_completo(ruta):
    tam = os.path.getsize(ruta) if os.path.exists(ruta) else 0
    cmd = [
        "ffprobe", "-v", "error",
        "-show_entries", "format=duration,bit_rate,format_name:stream=index,codec_type,codec_name,width,height,r_frame_rate,bit_rate,channels,sample_rate,duration:stream_tags=language,title,DURATION",
        "-of", "json", ruta
    ]
    res = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=25, creationflags=subprocess_flags())
    datos = json.loads(res.stdout or "{}")
    fmt = datos.get("format", {})
    streams = datos.get("streams", [])

    dur = float(fmt.get("duration", 0) or 0)
    br_tot = int(fmt.get("bit_rate", 0) or 0)
    videos = [s for s in streams if s.get("codec_type") == "video"]
    audios = [s for s in streams if s.get("codec_type") == "audio"]
    subs = [s for s in streams if s.get("codec_type") == "subtitle"]

    v_info = "Sin vídeo"
    res_px = (0, 0)
    v_codec = ""
    if videos:
        v = videos[0]
        v_codec = v.get("codec_name", "?").upper()
        w, h = int(v.get("width", 0) or 0), int(v.get("height", 0) or 0)
        res_px = (w, h)
        fps = v.get("r_frame_rate", "")
        v_br = int(v.get("bit_rate", 0) or 0)
        br_txt = f" | {v_br // 1000} kbps" if v_br > 0 else ""
        v_info = f"{v_codec} | {w}x{h} | {fps} fps{br_txt}"

    a_lista, a_cortas, durs_a = [], [], []
    for i, a in enumerate(audios):
        ac = a.get("codec_name", "?").upper()
        ch = a.get("channels", "?")
        lang = a.get("tags", {}).get("language", "und").upper()
        tit = a.get("tags", {}).get("title", "")
        da = obtener_duracion_stream(a)
        durs_a.append(da)
        da_txt = fmt_hms(da) if da > 0 else "?"
        tit_txt = f" [{tit}]" if tit else ""
        marca_corta = ""
        if 0 < da < (dur - 5.0):
            marca_corta = " ⚠️ INCOMPLETA"
            a_cortas.append(f"#{i+1} [{lang}] ({da_txt} vs {fmt_hms(dur)})")
        a_lista.append(f"#{i+1} [{lang}]{tit_txt}: {ac} {ch}ch ({da_txt}){marca_corta}")

    s_lista = []
    for i, s in enumerate(subs):
        sc = s.get("codec_name", "?").upper()
        lang = s.get("tags", {}).get("language", "und").upper()
        tit = s.get("tags", {}).get("title", "")
        tit_txt = f" [{tit}]" if tit else ""
        s_lista.append(f"#{i+1} [{lang}]{tit_txt}: {sc}")

    cmd_err = ["ffmpeg", "-v", "error", "-i", ruta, "-t", "3", "-f", "null", "-"]
    r_err = subprocess.run(cmd_err, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=20, creationflags=subprocess_flags())
    err_txt = (r_err.stderr or "").strip()

    return {
        "ruta": ruta, "nombre": os.path.basename(ruta), "tam": tam, "dur": dur,
        "br_tot": br_tot, "v_info": v_info, "res_px": res_px, "v_codec": v_codec,
        "audios": a_lista, "a_cortas": a_cortas, "durs_a": durs_a, "dur_obj": (obtener_duracion_stream(videos[0]) if (videos and obtener_duracion_stream(videos[0]) > 10) else (max(durs_a) if durs_a else dur)), "subs": s_lista, "errores": err_txt,
    }

def abrir_comparador_dos_videos(app, ruta1, ruta2):
    mostrar_overlay(app, "Comparando 2 vídeos", "Extrayendo metadatos y generando gráficas de ondas...")
    def _worker():
        try:
            d1 = _inspeccionar_video_completo(ruta1)
            d2 = _inspeccionar_video_completo(ruta2)
            ign = bool(getattr(app, "var_ignorar_micro", None) and app.var_ignorar_micro.get())
            pct_v = int(app.config.get("pct_vocal", 20) or 20)
            actualizar_overlay(app, f"Comparando huellas vocales ({pct_v}% del vídeo)...")
            res_voces = comparar_voces_dos_videos(ruta1, ruta2, pct_v)
            res_ondas, _ = preparar_datos_ondas([ruta1, ruta2], ign, cb_progreso=lambda t: actualizar_overlay(app, t))
            ondas_map = {item[0]: item for item in (res_ondas or [])}
            ocultar_overlay(app)
            app.root.after(0, lambda: _mostrar_ventana_comparacion(app, d1, d2, ondas_map.get(ruta1), ondas_map.get(ruta2), res_voces))
        except Exception as ex:
            ocultar_overlay(app)
            app.root.after(0, lambda e=str(ex): messagebox.showerror("Error comparando vídeos", e))
    threading.Thread(target=_worker, daemon=True).start()

def _renderizar_ondas_en_frame(parent, item_onda, pal):
    if not item_onda:
        ttk.Label(parent, text="No se pudieron generar ondas.", foreground="gray").pack(anchor="w")
        return
    _, _, dur_seg, pistas_render, saltos_vid = item_onda[:5]
    mapa_vid = item_onda[5] if len(item_onda) > 5 else None

    if mapa_vid:
        cv_v = tk.Canvas(parent, height=24, bg="#111111", highlightthickness=1, highlightbackground=pal["border"])
        cv_v.pack(fill=tk.X, pady=(2, 4))
        def _draw_v(ev, segs=mapa_vid.get('segmentos', []), d_tot=dur_seg):
            cv_v.delete("all")
            w = max(100, ev.width - 8)
            if d_tot > 0:
                for seg in segs:
                    t1, t2, act = float(seg[0]), float(seg[1]), bool(seg[2])
                    x1, x2 = 4 + (t1 / d_tot) * w, 4 + (t2 / d_tot) * w
                    if x2 > x1:
                        cv_v.create_rectangle(x1, 2, x2, 22, fill="#2ecc71" if act else "#111111", outline="")
            cv_v.create_text(8, 5, text="Vídeo", anchor="nw", fill="#ffffff", font=("Segoe UI", 7, "bold"))
        cv_v.bind("<Configure>", _draw_v)

    for p in pistas_render:
        tit = f" [{p['title']}]" if p.get("title") else ""
        etq_p = p.get("etiqueta") or f"Audio #{p.get('a_idx', 0)+1} [{str(p.get('lang', 'UND')).upper()}{tit}]"
        ttk.Label(parent, text=f"{etq_p}:", font=("Segoe UI", 8, "bold")).pack(anchor="w")
        cv = tk.Canvas(parent, height=52, bg=pal["panel"], highlightthickness=1, highlightbackground=pal["border"])
        cv.pack(fill=tk.X, pady=(1, 4))
        pil_img = Image.open(p["img_path"]) if p.get("img_path") and os.path.exists(p["img_path"]) else None

        def _draw_a(ev, canvas=cv, img=pil_img, pista=p, d_tot=dur_seg, saltos=saltos_vid):
            canvas.delete("all")
            w, h = max(100, ev.width - 8), 36
            if img is not None:
                ratio = (pista["dur_pista"] / d_tot) if (pista["es_corta"] and d_tot > 0) else 1.0
                w_onda = max(6, int(w * ratio))
                tk_img = ImageTk.PhotoImage(img.resize((w_onda, h), Image.Resampling.BILINEAR))
                canvas.tk_ref = tk_img
                canvas.create_image(4, 2, anchor="nw", image=tk_img)
            canvas.create_line(4, h + 2, 4 + w, h + 2, fill=pal["border"])
            if d_tot > 0 and pista["es_corta"]:
                xc = 4 + (pista["dur_pista"] / d_tot) * w
                canvas.create_line(xc, 2, xc, h + 2, fill="red", width=2)
                canvas.create_text(min(w - 95, xc + 3), 6, text=f"FIN ({int(pista['dur_pista']//60)}:{int(pista['dur_pista']%60):02d})", anchor="nw", fill="red", font=("Segoe UI", 7, "bold"))
            if d_tot > 0 and pista["a_idx"] == 0:
                for ti, tf, _ in saltos:
                    xs = 4 + (ti / d_tot) * w
                    canvas.create_line(xs, 2, xs, h + 2, fill="#ff8c00", width=2, dash=(3, 2))
            if d_tot > 0:
                mf, sf = divmod(int(d_tot), 60)
                canvas.create_text(4 + w, h + 10, text=f"{mf}:{sf:02d}", anchor="e", fill=pal["fg"], font=("Segoe UI", 7, "bold"))
        cv.bind("<Configure>", _draw_a)

def _ejecutar_trasplante_audio(app, ruta_origen, idx_a_orig, ruta_destino, idx_a_dest, desc_pista):
    nom_orig = os.path.basename(ruta_origen)
    nom_dest = os.path.basename(ruta_destino)
    if not messagebox.askyesno(
        "Confirmar Trasplante de Audio",
        f"Se va a trasplantar {desc_pista}:\n\n"
        f"• Origen (pista sana): {nom_orig} [Audio #{idx_a_orig + 1}]\n"
        f"• Destino (a reparar): {nom_dest} [sustituye Audio #{idx_a_dest + 1}]\n\n"
        "Se copiará sin pérdida de calidad (-c copy), conservando el resto de pistas, subtítulos y fuentes.\n"
        "El archivo destino original se guardará como .bak.\n\n"
        "¿Deseas continuar?"
    ):
        return

    mostrar_overlay(app, "Trasplantando pista de audio", f"Copiando Audio #{idx_a_orig + 1} hacia {nom_dest}...")
    def _worker():
        ext_dest = os.path.splitext(nom_dest)[1].lower() or ".mkv"
        es_mp4 = ext_dest in (".mp4", ".m4v", ".mov")
        temp_out = os.path.join(os.path.dirname(ruta_destino), f"TEMP_TRASP_{os.path.splitext(nom_dest)[0]}{ext_dest}")
        try:
            rp = subprocess.run(
                ["ffprobe", "-v", "error", "-show_entries", "format=duration:stream=index,codec_type,duration:stream_tags=language,title,DURATION", "-of", "json", ruta_destino],
                capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=20, creationflags=subprocess_flags()
            )
            info_d = json.loads(rp.stdout or "{}")
            streams_d = info_d.get("streams", [])
            vids_d = [s for s in streams_d if s.get("codec_type") == "video"]
            auds_d = [s for s in streams_d if s.get("codec_type") == "audio"]
            durs_ad = [obtener_duracion_stream(a) for a in auds_d if obtener_duracion_stream(a) > 0]
            dur_vd = obtener_duracion_stream(vids_d[0]) if vids_d else 0.0
            dur_dest = dur_vd if dur_vd > 10 else (max(durs_ad) if durs_ad else float(info_d.get("format", {}).get("duration", 0) or 0))

            # Mapear vídeo del destino, todas las pistas de audio en su orden (sustituyendo idx_a_dest por 1:a:idx_a_orig), subtítulos y fuentes
            map_args = ["-map", "0:v", "-map_metadata", "0", "-map_chapters", "0"]
            for i_a, st_a in enumerate(auds_d):
                if i_a == idx_a_dest:
                    map_args.extend(["-map", f"1:a:{idx_a_orig}"])
                    tags_a = st_a.get("tags", {})
                    if tags_a.get("language"):
                        map_args.extend([f"-metadata:s:a:{i_a}", f"language={tags_a['language']}"])
                    if tags_a.get("title"):
                        map_args.extend([f"-metadata:s:a:{i_a}", f"title={tags_a['title']}"])
                else:
                    map_args.extend(["-map", f"0:a:{i_a}"])

            if es_mp4:
                map_args.extend(["-map", "0:s?", "-c:v", "copy", "-c:a", "copy", "-c:s", "mov_text"])
            else:
                map_args.extend(["-map", "0:s?", "-map", "0:t?", "-c", "copy"])
            if dur_dest > 10:
                map_args.extend(["-t", f"{dur_dest:.2f}"])

            cmd = ["ffmpeg", "-y", "-v", "error", "-i", ruta_destino, "-i", ruta_origen] + map_args + [temp_out]
            res = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=240, creationflags=subprocess_flags())

            if res.returncode == 0 and os.path.exists(temp_out):
                ok_b, info_b = _validar_y_reemplazar_con_bak(ruta_destino, temp_out, dur_dest)
                ocultar_overlay(app)
                if ok_b:
                    app.actualizar_estado_ui(f"✅ Audio trasplantado correctamente en {nom_dest}.")
                    app.root.after(0, lambda: messagebox.showinfo("Trasplante Completado", f"Pista de audio trasplantada con éxito en:\n{censurar_ruta(info_b)}\n\n(Original guardado como .bak)"))
                else:
                    app.root.after(0, lambda e=info_b: messagebox.showerror("Validación fallida", f"No se reemplazó el archivo:\n{e}"))
            else:
                ocultar_overlay(app)
                err_t = (res.stderr or "Error desconocido")[:300]
                app.root.after(0, lambda e=err_t: messagebox.showerror("Error FFmpeg", f"No se pudo trasplantar el audio:\n{e}"))
        except subprocess.TimeoutExpired:
            ocultar_overlay(app)
            app.root.after(0, lambda: messagebox.showerror("Tiempo de espera agotado", "FFmpeg tardó demasiado trasplantando el audio (TimeoutExpired)."))
        except Exception as ex:
            ocultar_overlay(app)
            app.root.after(0, lambda e=str(ex): messagebox.showerror("Error al trasplantar", e))
        finally:
            if os.path.exists(temp_out):
                try: os.remove(temp_out)
                except Exception: pass
    threading.Thread(target=_worker, daemon=True).start()
def _mostrar_ventana_comparacion(app, d1, d2, onda1=None, onda2=None, res_voces=None):
    oscuro = bool(getattr(app, "var_modo_oscuro", None) and app.var_modo_oscuro.get())
    pal = obtener_paleta(oscuro)

    win = tk.Toplevel(app.root)
    win.title("⚖️ Comparador Técnico y Visual de 2 Vídeos")
    win.geometry("1120x820")
    win.configure(bg=pal["bg"])
    win.resizable(True, True)

    frm = ttk.Frame(win, padding="10")
    frm.pack(fill=tk.BOTH, expand=True)

    notas = []
    if d1["a_cortas"]:
        notas.append(f"⚠️ Vídeo 1 tiene pistas incompletas: {', '.join(d1['a_cortas'])}.")
    if d2["a_cortas"]:
        notas.append(f"⚠️ Vídeo 2 tiene pistas incompletas: {', '.join(d2['a_cortas'])}.")
    if d1["a_cortas"] and not d2["a_cortas"]:
        notas.append("✅ Recomendación: Vídeo 2 tiene todas sus pistas de audio íntegras.")
    elif d2["a_cortas"] and not d1["a_cortas"]:
        notas.append("✅ Recomendación: Vídeo 1 tiene todas sus pistas de audio íntegras.")

    if abs(d1["dur"] - d2["dur"]) > 5:
        mas_largo = "Vídeo 1" if d1["dur"] > d2["dur"] else "Vídeo 2"
        notas.append(f"• Duración: {mas_largo} tiene más metraje ({fmt_hms(d1['dur'])} vs {fmt_hms(d2['dur'])}).")
    if d1["res_px"] != d2["res_px"]:
        mayor_res = "Vídeo 1" if (d1["res_px"][0] * d1["res_px"][1]) > (d2["res_px"][0] * d2["res_px"][1]) else "Vídeo 2"
        notas.append(f"• Resolución: {mayor_res} tiene mayor resolución ({d1['res_px'][0]}x{d1['res_px'][1]} vs {d2['res_px'][0]}x{d2['res_px'][1]}).")
    if len(d1["audios"]) != len(d2["audios"]):
        mas_aud = "Vídeo 1" if len(d1["audios"]) > len(d2["audios"]) else "Vídeo 2"
        notas.append(f"• Pistas de audio: {mas_aud} incluye más pistas ({len(d1['audios'])} vs {len(d2['audios'])}).")
    if bool(d1["errores"]) != bool(d2["errores"]):
        sano = "Vídeo 1" if not d1["errores"] else "Vídeo 2"
        notas.append(f"• Integridad: {sano} no presenta errores de decodificación al inicio.")

    if res_voces:
        for i1, l1, i2, l2, sim, est_v in res_voces:
            ico = "✅" if sim >= 85.0 else ("🟡" if sim >= 60.0 else "🔴")
            notas.append(f"🎙️ Voces V1 Audio #{i1+1} [{l1}] ↔ V2 Audio #{i2+1} [{l2}]: {sim:.1f}% -> {ico} {est_v}")
    resumen_txt = "\n".join(notas) if notas else "• Ambos archivos tienen duración, resolución y pistas equivalentes."
    lbl_res = ttk.LabelFrame(frm, text="💡 Resumen Comparativo", padding="8")
    lbl_res.pack(fill=tk.X, pady=(0, 8))
    lbl_resumen_txt = ttk.Label(lbl_res, text=resumen_txt, font=("Segoe UI", 9, "bold"), foreground="#1f77b4", justify=tk.LEFT)
    lbl_resumen_txt.pack(anchor="w")

    grid = ttk.Frame(frm)
    grid.pack(fill=tk.BOTH, expand=True)
    grid.columnconfigure(0, weight=1, uniform="cmp")
    grid.columnconfigure(1, weight=1, uniform="cmp")
    grid.rowconfigure(0, weight=1)

    for col_idx, (titulo_col, d, onda_item) in enumerate((("🎬 VÍDEO 1", d1, onda1), ("🎬 VÍDEO 2", d2, onda2))):
        panel = ttk.LabelFrame(grid, text=titulo_col, padding="8")
        panel.grid(row=0, column=col_idx, sticky="nsew", padx=(0 if col_idx == 0 else 5, 5 if col_idx == 0 else 0))

        txt = tk.Text(panel, height=9, wrap=tk.WORD, font=("Consolas", 9), bg=pal["panel"], fg=pal["fg"], relief=tk.FLAT, padx=6, pady=6)
        txt.pack(fill=tk.X, pady=(0, 6))

        br_kbps = f"{d['br_tot'] // 1000} kbps" if d["br_tot"] > 0 else "N/D"
        cuerpo = (
            f"Archivo: {d['nombre']}\n"
            f"Tamaño: {formatear_tamano(d['tam'])} | Duración: {fmt_hms(d['dur'])} | Bitrate: {br_kbps}\n"
            f"Vídeo: {d['v_info']}\n"
            f"Audios ({len(d['audios'])}): " + (" | ".join(d["audios"]) if d["audios"] else "Sin audio") + "\n"
            f"Subtítulos ({len(d['subs'])}): " + (" | ".join(d["subs"]) if d["subs"] else "Sin subtítulos") + "\n"
            f"Integridad: " + (f"⚠️ {d['errores'][:140]}" if d["errores"] else "✅ Limpio sin errores iniciales")
        )
        txt.insert("1.0", cuerpo)
        txt.config(state=tk.DISABLED)

        frm_ondas = ttk.LabelFrame(panel, text="📊 Gráfica de Ondas y Vídeo", padding="6")
        frm_ondas.pack(fill=tk.BOTH, expand=True)
        _renderizar_ondas_en_frame(frm_ondas, onda_item, pal)

    btn_bar = ttk.Frame(frm)
    btn_bar.pack(fill=tk.X, pady=(8, 0))

    # Mostrar botones "Trasplantar sonido" si el idioma coincide y la pista origen cubre la duración de la pista de vídeo (o audio principal) del destino
    if res_voces:
        pares_mismo_idioma = [(i1, l1, i2, l2) for (i1, l1, i2, l2, sim, _) in res_voces if sim >= 82.0 or (l1 != "UND" and l1 == l2)]
        vistos_btn = set()
        dur_obj1 = d1.get("dur_obj", d1["dur"])
        dur_obj2 = d2.get("dur_obj", d2["dur"])

        for i1, l1, i2, l2 in pares_mismo_idioma:
            if (i1, i2) in vistos_btn:
                continue
            vistos_btn.add((i1, i2))
            etq_lang = l1 if l1 != "UND" else l2
            da1 = d1["durs_a"][i1] if i1 < len(d1["durs_a"]) else 0.0
            da2 = d2["durs_a"][i2] if i2 < len(d2["durs_a"]) else 0.0

            # ¿Sirve Audio #i1 de V1 para V2? (cubre dur_obj2)
            v1_cubre_v2 = (da1 > 10 and abs(da1 - dur_obj2) <= 15.0)
            # ¿Sirve Audio #i2 de V2 para V1? (cubre dur_obj1)
            v2_cubre_v1 = (da2 > 10 and abs(da2 - dur_obj1) <= 15.0)

            if v1_cubre_v2:
                ttk.Button(
                    btn_bar,
                    text=f"🔄 Trasplantar Audio #{i1+1} [{etq_lang}] de V1 → V2",
                    command=lambda r_o=d1["ruta"], ia_o=i1, r_d=d2["ruta"], ia_d=i2, lg=etq_lang: _ejecutar_trasplante_audio(app, r_o, ia_o, r_d, ia_d, f"Audio [{lg}]")
                ).pack(side=tk.LEFT, padx=(0, 6))
            if v2_cubre_v1:
                ttk.Button(
                    btn_bar,
                    text=f"🔄 Trasplantar Audio #{i2+1} [{etq_lang}] de V2 → V1",
                    command=lambda r_o=d2["ruta"], ia_o=i2, r_d=d1["ruta"], ia_d=i1, lg=etq_lang: _ejecutar_trasplante_audio(app, r_o, ia_o, r_d, ia_d, f"Audio [{lg}]")
                ).pack(side=tk.LEFT, padx=(0, 6))

    def _reanalizar_voces_100():
        mostrar_overlay(app, "Reanalizando voces (100% profundo)", "Comparando el 100% del metraje con margen ampliado (±90s)...")
        def _wrk():
            try:
                nuevas_voces = comparar_voces_dos_videos(d1["ruta"], d2["ruta"], pct_video=100, margen_desfase=90.0)
                ocultar_overlay(app)
                def _upd_ui():
                    nuevas_notas = []
                    if d1["a_cortas"]:
                        nuevas_notas.append(f"⚠️ Vídeo 1 tiene pistas incompletas: {', '.join(d1['a_cortas'])}.")
                    if d2["a_cortas"]:
                        nuevas_notas.append(f"⚠️ Vídeo 2 tiene pistas incompletas: {', '.join(d2['a_cortas'])}.")
                    if d1["a_cortas"] and not d2["a_cortas"]:
                        nuevas_notas.append("✅ Recomendación: Vídeo 2 tiene todas sus pistas de audio íntegras.")
                    elif d2["a_cortas"] and not d1["a_cortas"]:
                        nuevas_notas.append("✅ Recomendación: Vídeo 1 tiene todas sus pistas de audio íntegras.")
                    if abs(d1["dur"] - d2["dur"]) > 5:
                        mas_largo = "Vídeo 1" if d1["dur"] > d2["dur"] else "Vídeo 2"
                        nuevas_notas.append(f"• Duración: {mas_largo} tiene más metraje ({fmt_hms(d1['dur'])} vs {fmt_hms(d2['dur'])}).")
                    if nuevas_voces:
                        for i1, l1, i2, l2, sim, est_v in nuevas_voces:
                            ico = "✅" if sim >= 80.0 else ("🟡" if sim >= 72.0 else "🔴")
                            nuevas_notas.append(f"🎙️ [100%] Voces V1 Audio #{i1+1} [{l1}] ↔ V2 Audio #{i2+1} [{l2}]: {sim:.1f}% -> {ico} {est_v}")
                    lbl_resumen_txt.config(text="\n".join(nuevas_notas))
                app.root.after(0, _upd_ui)
            except Exception as ex:
                ocultar_overlay(app)
                app.root.after(0, lambda e=str(ex): messagebox.showerror("Error reanalizando voces", e))
        threading.Thread(target=_wrk, daemon=True).start()

    ttk.Button(btn_bar, text="🔄 Reanalizar voces (100% profundo)", command=_reanalizar_voces_100).pack(side=tk.LEFT, padx=(0, 6))
    ttk.Button(btn_bar, text="🧬 Trasplantar pistas / montar vídeo...", command=lambda: abrir_dialogo_trasplante_completo(app, d1, d2)).pack(side=tk.LEFT, padx=(0, 6))
    ttk.Button(btn_bar, text="Cerrar", command=win.destroy).pack(side=tk.RIGHT)