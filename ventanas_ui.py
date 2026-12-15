import json
import os
import re
import subprocess
import threading
import tkinter as tk
from tkinter import ttk
from config_db import censurar_ruta
from motor_ffmpeg import subprocess_flags

def abrir_ventana_ondas(app, resultados_por_video, ancho_w):
    if not resultados_por_video:
        return
    win = tk.Toplevel(app.root)
    win.title("Gráfica de Ondas por Pista de Audio")
    win.geometry("1220x680")

    notebook = ttk.Notebook(win)
    notebook.pack(fill=tk.BOTH, expand=True, padx=8, pady=8)

    for vid, nombre, duracion_seg, pistas_render, saltos_vid in resultados_por_video:
        tab = ttk.Frame(notebook, padding="8")
        notebook.add(tab, text=nombre[:28])

        header_tab = ttk.Frame(tab)
        header_tab.pack(fill=tk.X, pady=(0, 6))
        ttk.Label(header_tab, text=f"Archivo: {censurar_ruta(vid)}", font=("Segoe UI", 9, "bold")).pack(side=tk.TOP, anchor="w", pady=(0, 4))

        if not pistas_render:
            ttk.Label(tab, text="⚠️ Este archivo no contiene pistas de audio.", foreground="red").pack(expand=True)
            continue

        durs_validas = [p["dur_pista"] for p in pistas_render if p["dur_pista"] > 0]
        if durs_validas and duracion_seg > 0 and max(durs_validas) < (duracion_seg - 10):
            fin_real = max(durs_validas)
            ttk.Button(
                header_tab,
                text=f"✂️ Recortar vídeo sobrante en {int(fin_real//60)}:{int(fin_real%60):02d}",
                command=lambda v=vid: app.iniciar_recortar_video([v])
            ).pack(side=tk.LEFT, padx=(0, 6))

        if len(pistas_render) >= 2:
            dur_p1 = pistas_render[0]["dur_pista"]
            dur_p2 = pistas_render[1]["dur_pista"]
            if 0 < dur_p1 < (max(duracion_seg, dur_p2) - 3):
                ttk.Button(
                    header_tab,
                    text=f"🩹 Rellenar Pista 1 desde {int(dur_p1//60)}:{int(dur_p1%60):02d} con Pista 2",
                    command=lambda v=vid: app.iniciar_pegar_audio(v)
                ).pack(side=tk.LEFT, padx=(0, 6))
            elif 0 < dur_p2 < (max(duracion_seg, dur_p1) - 3):
                ttk.Button(
                    header_tab,
                    text=f"🩹 Rellenar Pista 2 desde {int(dur_p2//60)}:{int(dur_p2%60):02d} con Pista 1",
                    command=lambda v=vid: app.iniciar_pegar_audio(v)
                ).pack(side=tk.LEFT, padx=(0, 6))

        for p in pistas_render:
            a_idx = p["a_idx"]
            alto_pista = p["alto_pista"]
            ttk.Label(tab, text=f"Pista Audio #{a_idx + 1} [{p['idioma']} - {p['codec']}]:", font=("Segoe UI", 8, "bold")).pack(anchor="w", pady=(4, 0))

            if p["img_path"]:
                foto = tk.PhotoImage(file=p["img_path"])
                app.ondas_imagenes.append(foto)

                canvas = tk.Canvas(tab, width=ancho_w + 20, height=alto_pista + 38, bg="#f0f0f0", highlightthickness=0)
                canvas.pack(pady=(0, 4))
                canvas.create_image(10, 4, anchor="nw", image=foto)

                y_eje = alto_pista + 8
                canvas.create_line(10, y_eje, 10 + ancho_w, y_eje, fill="#333333", width=1.5)

                if duracion_seg > 0:
                    if p["es_corta"]:
                        x_corte = 10 + max(20, int(ancho_w * (p["dur_pista"] / duracion_seg)))
                        canvas.create_line(x_corte, 4, x_corte, y_eje, fill="red", width=2)
                        canvas.create_text(x_corte + 4, 14, text=f"FIN AUDIO ({int(p['dur_pista']//60)}:{int(p['dur_pista']%60):02d})", anchor="nw", fill="red", font=("Segoe UI", 8, "bold"))

                    if a_idx == 0:
                        for t_ini, t_fin, diff in saltos_vid:
                            x_s = 10 + (t_ini / duracion_seg) * ancho_w
                            canvas.create_line(x_s, 4, x_s, y_eje, fill="#ff8c00", width=2, dash=(4, 2))
                            m1, s1 = divmod(int(t_ini), 60)
                            m2, s2 = divmod(int(t_fin), 60)
                            canvas.create_text(x_s + 4, 28, text=f"SALTO {m1}:{s1:02d}->{m2}:{s2:02d}", anchor="nw", fill="#d96b00", font=("Segoe UI", 8, "bold"))

                    for t_err in p["tiempos_fallo"]:
                        x_err = 10 + (t_err / duracion_seg) * ancho_w
                        canvas.create_line(x_err, 4, x_err, y_eje, fill="red", width=2)

                    total_min = int(duracion_seg // 60)
                    paso_min = 1 if total_min <= 20 else (2 if total_min <= 45 else (5 if total_min <= 120 else 10))
                    for m in range(0, total_min + 1):
                        x = 10 + ((m * 60) / duracion_seg) * ancho_w
                        if x > 10 + ancho_w - 42:
                            break
                        if m % paso_min == 0:
                            canvas.create_line(x, y_eje, x, y_eje + 7, fill="#111111", width=1.5)
                            canvas.create_text(x, y_eje + 16, text=f"{m}m", font=("Segoe UI", 8, "bold"), fill="#111111")
                        else:
                            canvas.create_line(x, y_eje, x, y_eje + 4, fill="#777777", width=1)
                    min_f, seg_f = divmod(int(duracion_seg), 60)
                    canvas.create_line(10 + ancho_w, y_eje, 10 + ancho_w, y_eje + 7, fill="#b22222", width=1.5)
                    canvas.create_text(10 + ancho_w, y_eje + 16, text=f"{min_f}:{seg_f:02d}", font=("Segoe UI", 8, "bold"), fill="#b22222", anchor="e")
            else:
                ttk.Label(tab, text=f"❌ Pista Audio #{a_idx + 1} [{p['idioma']}] corrupta o ilegible.", foreground="red").pack(anchor="w")

def abrir_ventana_diagnostico(root, ruta):
    win = tk.Toplevel(root)
    win.title(f"🔍 Análisis Profundo - {os.path.basename(ruta)}")
    win.geometry("820x520")

    top_f = ttk.Frame(win, padding="8")
    top_f.pack(fill=tk.X)
    ttk.Label(top_f, text=f"Archivo: {censurar_ruta(ruta)}", font=("Segoe UI", 9, "bold")).pack(side=tk.LEFT)

    pb = ttk.Progressbar(win, mode="indeterminate")
    pb.pack(fill=tk.X, padx=8, pady=(0, 6))
    pb.start(15)

    txt_frame = ttk.Frame(win, padding="8")
    txt_frame.pack(fill=tk.BOTH, expand=True)

    txt = tk.Text(txt_frame, wrap=tk.WORD, font=("Consolas", 9))
    scroll = ttk.Scrollbar(txt_frame, orient=tk.VERTICAL, command=txt.yview)
    txt.configure(yscrollcommand=scroll.set)
    txt.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
    scroll.pack(side=tk.RIGHT, fill=tk.Y)

    txt.insert(tk.END, "Ejecutando decodificación completa de principio a fin (100%) con FFmpeg...\nPor favor espera unos segundos...\n\n")

    btn_f = ttk.Frame(win, padding="8")
    btn_f.pack(fill=tk.X)
    ttk.Button(btn_f, text="📋 Copiar informe", command=lambda: (root.clipboard_clear(), root.clipboard_append(txt.get("1.0", tk.END)))).pack(side=tk.RIGHT)

    def _worker():
        cmd_p = ["ffprobe", "-v", "error", "-show_entries", "format=format_name,duration,bit_rate:stream=index,codec_type,codec_name,width,height,r_frame_rate,channels,sample_rate:stream_tags=language,title,DURATION", "-of", "json", ruta]
        res_p = subprocess.run(cmd_p, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30, creationflags=subprocess_flags())
        info_json = json.loads(res_p.stdout or "{}")

        cmd_f = ["ffmpeg", "-v", "warning", "-stats", "-stats_period", "0.5", "-i", ruta, "-f", "null", "-"]
        res_f = subprocess.run(cmd_f, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=600, creationflags=subprocess_flags())

        ultimo_t = 0.0
        eventos = []
        for linea in (res_f.stderr or "").splitlines():
            m_t = re.search(r"time=(\d+):(\d+):(\d+\.\d+)", linea)
            if m_t:
                ultimo_t = int(m_t.group(1))*3600 + int(m_t.group(2))*60 + float(m_t.group(3))
            elif linea.strip() and not linea.startswith("frame=") and not linea.startswith("size=") and "Discarding stream metadata" not in linea:
                m_min, m_seg = divmod(int(ultimo_t), 60)
                eventos.append((ultimo_t, f"[{m_min:02d}:{m_seg:02d}] {linea.strip()}"))

        lineas_out = ["=== RESUMEN DEL DIAGNÓSTICO ==="]
        fmt = info_json.get("format", {})
        dur_tot = float(fmt.get("duration", 0))
        lineas_out.append(f"Contenedor: {fmt.get('format_name', 'N/A')} | Duración: {int(dur_tot//60)}:{int(dur_tot%60):02d} | Bitrate: {int(int(fmt.get('bit_rate', 0))/1000)} kbps")

        for s in info_json.get("streams", []):
            idx = s.get("index")
            ctype = s.get("codec_type", "").upper()
            cname = s.get("codec_name", "")
            tags = s.get("tags", {})
            lang = tags.get("language", "")
            if ctype == "VIDEO":
                lineas_out.append(f"  Stream #{idx} [VIDEO]: {cname} {s.get('width')}x{s.get('height')} @ {s.get('r_frame_rate')} fps")
            elif ctype == "AUDIO":
                lineas_out.append(f"  Stream #{idx} [AUDIO {lang}]: {cname} ({s.get('channels')} ch, {s.get('sample_rate')} Hz) | Tag DURATION: {tags.get('DURATION', 'N/A')}")

        lineas_out.append("")
        if not eventos:
            lineas_out.append("✅ RESULTADO: 0 errores ni advertencias en toda la decodificación de principio a fin. El archivo está 100% sano.")
        else:
            t_min = min(e[0] for e in eventos)
            t_max = max(e[0] for e in eventos)
            span = t_max - t_min
            lineas_out.append(f"⚠️ TOTAL DE AVISOS DETECTADOS: {len(eventos)}")
            lineas_out.append(f"⏱️ RANGO TEMPORAL AFECTADO: Desde {int(t_min//60):02d}:{int(t_min%60):02d} hasta {int(t_max//60):02d}:{int(t_max%60):02d} (duración del tramo: {span:.1f}s)")
            if span <= 2.0 or len(eventos) <= 10:
                lineas_out.append("💡 DIAGNÓSTICO: Fallo puntual aislado (< 2 segundos). Suele ser un micro-artefacto imperceptible o de cabecera.")
            else:
                lineas_out.append("💡 DIAGNÓSTICO: Errores recurrentes o prolongados a lo largo del archivo.")
            lineas_out.append("\n=== DETALLE CRONOLÓGICO ===")
            for _, txt_ev in eventos[:200]:
                lineas_out.append(txt_ev)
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
