import json
import os
import subprocess
import threading
import tkinter as tk
from tkinter import messagebox, ttk
from config_db import censurar_ruta, fmt_hms
from motor_ffmpeg import obtener_duracion_stream, subprocess_flags
from ui_overlay import mostrar_overlay, ocultar_overlay
from ui_tema import obtener_paleta
from utilidades_reparacion import _validar_y_reemplazar_con_bak

def abrir_dialogo_trasplante_completo(app, d1, d2):
    oscuro = bool(getattr(app, "var_modo_oscuro", None) and app.var_modo_oscuro.get())
    pal = obtener_paleta(oscuro)

    win = tk.Toplevel(app.root)
    win.title("🧬 Trasplantar Pistas / Montar Vídeo (Audio, Subtítulos y Capítulos)")
    win.geometry("820x640")
    win.resizable(True, True)
    win.configure(bg=pal["bg"])

    frm = ttk.Frame(win, padding="12")
    frm.pack(fill=tk.BOTH, expand=True)

    f_base = ttk.LabelFrame(frm, text="1. Vídeo Base (aporta la imagen de mayor calidad y recibe las pistas)", padding="8")
    f_base.pack(fill=tk.X, pady=(0, 8))

    res1 = d1["res_px"][0] * d1["res_px"][1]
    res2 = d2["res_px"][0] * d2["res_px"][1]
    def_base = 1 if (res1 > res2 or (res1 == res2 and d1["br_tot"] >= d2["br_tot"])) else 2
    var_base = tk.IntVar(value=def_base)

    ttk.Radiobutton(f_base, text=f"Usar VÍDEO 1 como base: {d1['nombre']} ({d1['v_info']})", variable=var_base, value=1).pack(anchor="w", pady=2)
    ttk.Radiobutton(f_base, text=f"Usar VÍDEO 2 como base: {d2['nombre']} ({d2['v_info']})", variable=var_base, value=2).pack(anchor="w", pady=2)

    f_pistas = ttk.LabelFrame(frm, text="2. Selecciona las pistas de Audio y Subtítulos a incluir en el montaje", padding="8")
    f_pistas.pack(fill=tk.BOTH, expand=True, pady=(0, 8))

    canvas_sc = tk.Canvas(f_pistas, bg=pal["panel"], highlightthickness=0)
    sb = ttk.Scrollbar(f_pistas, orient=tk.VERTICAL, command=canvas_sc.yview)
    inner = ttk.Frame(canvas_sc)
    inner.bind("<Configure>", lambda e: canvas_sc.configure(scrollregion=canvas_sc.bbox("all")))
    canvas_sc.create_window((0, 0), window=inner, anchor="nw")
    canvas_sc.configure(yscrollcommand=sb.set)
    canvas_sc.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
    sb.pack(side=tk.RIGHT, fill=tk.Y)

    checks_audio, checks_subs = [], []

    def _leer_streams_detallados(ruta):
        rp = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "stream=index,codec_type,codec_name,channels:stream_tags=language,title,DURATION", "-of", "json", ruta],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=20, creationflags=subprocess_flags()
        )
        sts = json.loads(rp.stdout or "{}").get("streams", [])
        return [s for s in sts if s.get("codec_type") == "audio"], [s for s in sts if s.get("codec_type") == "subtitle"]

    auds1, subs1 = _leer_streams_detallados(d1["ruta"])
    auds2, subs2 = _leer_streams_detallados(d2["ruta"])

    ttk.Label(inner, text="🎙️ PISTAS DE AUDIO:", font=("Segoe UI", 9, "bold")).pack(anchor="w", pady=(2, 4))
    for v_num, d_inf, lista_a in ((1, d1, auds1), (2, d2, auds2)):
        dur_ref = d_inf.get("dur_obj", d_inf["dur"])
        for idx_a, st_a in enumerate(lista_a):
            lang = st_a.get("tags", {}).get("language", "und").upper()
            tit = st_a.get("tags", {}).get("title", "")
            codec = st_a.get("codec_name", "?").upper()
            ch = st_a.get("channels", "?")
            da = obtener_duracion_stream(st_a)
            incompleta = (0 < da < (dur_ref - 5.0))
            var_chk = tk.BooleanVar(value=((v_num == def_base) and (not incompleta)))
            aviso = " ⚠️ INCOMPLETA" if incompleta else ""
            tit_txt = f" [{tit}]" if tit else ""
            lbl_txt = f"Vídeo {v_num} → Audio #{idx_a+1} [{lang}]{tit_txt} ({codec} {ch}ch | {fmt_hms(da)}){aviso}"
            ttk.Checkbutton(inner, text=lbl_txt, variable=var_chk).pack(anchor="w", padx=10, pady=1)
            checks_audio.append((var_chk, v_num, idx_a, lang, tit))

    ttk.Label(inner, text="💬 PISTAS DE SUBTÍTULOS (incluye fuentes adjuntas):", font=("Segoe UI", 9, "bold")).pack(anchor="w", pady=(10, 4))
    if not subs1 and not subs2:
        ttk.Label(inner, text="  (Ninguno de los dos vídeos contiene subtítulos)", foreground="gray").pack(anchor="w", padx=10)
    for v_num, lista_s in ((1, subs1), (2, subs2)):
        for idx_s, st_s in enumerate(lista_s):
            lang = st_s.get("tags", {}).get("language", "und").upper()
            tit = st_s.get("tags", {}).get("title", "")
            codec = st_s.get("codec_name", "?").upper()
            var_chk = tk.BooleanVar(value=(v_num == def_base))
            tit_txt = f" [{tit}]" if tit else ""
            lbl_txt = f"Vídeo {v_num} → Subtítulo #{idx_s+1} [{lang}]{tit_txt} ({codec})"
            ttk.Checkbutton(inner, text=lbl_txt, variable=var_chk).pack(anchor="w", padx=10, pady=1)
            checks_subs.append((var_chk, v_num, idx_s, lang, tit))

    f_cap = ttk.LabelFrame(frm, text="3. Capítulos / Marcas de tiempo", padding="8")
    f_cap.pack(fill=tk.X, pady=(0, 8))
    var_caps = tk.IntVar(value=def_base)
    ttk.Radiobutton(f_cap, text="Conservar capítulos del Vídeo 1", variable=var_caps, value=1).pack(side=tk.LEFT, padx=(0, 14))
    ttk.Radiobutton(f_cap, text="Conservar capítulos del Vídeo 2", variable=var_caps, value=2).pack(side=tk.LEFT, padx=(0, 14))
    ttk.Radiobutton(f_cap, text="Sin capítulos", variable=var_caps, value=0).pack(side=tk.LEFT)

    def _lanzar_montaje():
        base_num = var_base.get()
        ruta_dest = d1["ruta"] if base_num == 1 else d2["ruta"]
        dur_dest = d1.get("dur_obj", d1["dur"]) if base_num == 1 else d2.get("dur_obj", d2["dur"])
        nom_dest = os.path.basename(ruta_dest)

        auds_sel = [(v_n, i_a, lg, tt) for (vc, v_n, i_a, lg, tt) in checks_audio if vc.get()]
        subs_sel = [(v_n, i_s, lg, tt) for (vc, v_n, i_s, lg, tt) in checks_subs if vc.get()]
        cap_src = var_caps.get()

        if not auds_sel:
            messagebox.showwarning("Sin audio", "Debes seleccionar al menos una pista de audio para el montaje.")
            return

        if not messagebox.askyesno(
            "Confirmar Montaje de Vídeo",
            f"Se montará el nuevo archivo sobre:\n{nom_dest}\n\n"
            f"• Vídeo base: Vídeo {base_num}\n"
            f"• Pistas de audio: {len(auds_sel)} | Subtítulos: {len(subs_sel)}\n"
            f"• El original se guardará como .bak sin sobrescribir.\n\n¿Deseas continuar?"
        ):
            return

        win.destroy()
        mostrar_overlay(app, "Montando vídeo personalizado", f"Empaquetando pistas en {nom_dest} (-c copy)...")

        def _worker():
            ext_dest = os.path.splitext(nom_dest)[1].lower() or ".mkv"
            es_mp4 = ext_dest in (".mp4", ".m4v", ".mov")
            temp_out = os.path.join(os.path.dirname(ruta_dest), f"TEMP_MONTAJE_{os.path.splitext(nom_dest)[0]}{ext_dest}")
            try:
                idx_in_vid = 0 if base_num == 1 else 1
                cmd = ["ffmpeg", "-y", "-v", "error", "-i", d1["ruta"], "-i", d2["ruta"]]
                map_args = ["-map", f"{idx_in_vid}:v:0"]
                meta_args = ["-map_metadata", str(idx_in_vid)]

                if cap_src == 1:
                    meta_args.extend(["-map_chapters", "0"])
                elif cap_src == 2:
                    meta_args.extend(["-map_chapters", "1"])
                else:
                    meta_args.extend(["-map_chapters", "-1"])

                for out_a_i, (v_n, i_a, lg, tt) in enumerate(auds_sel):
                    in_idx = 0 if v_n == 1 else 1
                    map_args.extend(["-map", f"{in_idx}:a:{i_a}"])
                    if lg and lg != "UND":
                        meta_args.extend([f"-metadata:s:a:{out_a_i}", f"language={lg.lower()}"])
                    if tt:
                        meta_args.extend([f"-metadata:s:a:{out_a_i}", f"title={tt}"])

                for out_s_i, (v_n, i_s, lg, tt) in enumerate(subs_sel):
                    in_idx = 0 if v_n == 1 else 1
                    map_args.extend(["-map", f"{in_idx}:s:{i_s}"])
                    if lg and lg != "UND":
                        meta_args.extend([f"-metadata:s:s:{out_s_i}", f"language={lg.lower()}"])
                    if tt:
                        meta_args.extend([f"-metadata:s:s:{out_s_i}", f"title={tt}"])

                map_args.extend(["-map", "0:t?", "-map", "1:t?"])
                cmd.extend(map_args + ["-c", "copy"] + meta_args + [temp_out])
                res = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300, creationflags=subprocess_flags())

                if res.returncode == 0 and os.path.exists(temp_out):
                    ok_b, info_b = _validar_y_reemplazar_con_bak(ruta_dest, temp_out, dur_dest)
                    ocultar_overlay(app)
                    if ok_b:
                        app.actualizar_estado_ui(f"✅ Montaje completado en {nom_dest}.")
                        app.root.after(0, lambda: messagebox.showinfo("Montaje Completado", f"Archivo montado con éxito:\n{censurar_ruta(info_b)}\n\n(Original guardado como .bak)"))
                    else:
                        app.root.after(0, lambda e=info_b: messagebox.showerror("Validación fallida", f"No se reemplazó el archivo:\n{e}"))
                else:
                    ocultar_overlay(app)
                    err_t = (res.stderr or "Error desconocido")[:300]
                    app.root.after(0, lambda e=err_t: messagebox.showerror("Error FFmpeg", f"No se pudo montar el MKV:\n{e}"))
            except subprocess.TimeoutExpired:
                ocultar_overlay(app)
                app.root.after(0, lambda: messagebox.showerror("Tiempo de espera agotado", "FFmpeg tardó demasiado realizando el montaje MKV (TimeoutExpired)."))
            except Exception as ex:
                ocultar_overlay(app)
                app.root.after(0, lambda e=str(ex): messagebox.showerror("Error en montaje", e))
            finally:
                if os.path.exists(temp_out):
                    try: os.remove(temp_out)
                    except Exception: pass
        threading.Thread(target=_worker, daemon=True).start()

    btn_f = ttk.Frame(frm)
    btn_f.pack(fill=tk.X)
    ttk.Button(btn_f, text="✅ Montar vídeo con pistas seleccionadas", command=_lanzar_montaje).pack(side=tk.LEFT)
    ttk.Button(btn_f, text="Cancelar", command=win.destroy).pack(side=tk.RIGHT)