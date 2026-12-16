import os
import re
import sqlite3
import tkinter as tk
from collections import Counter, defaultdict
from tkinter import ttk
from config_db import censurar_ruta, formatear_tamano
from ui_tema import obtener_paleta

def _desglosar_tiempo(total_seg):
    s = max(0, int(total_seg))
    anios, rem = divmod(s, 365 * 86400)
    meses, rem = divmod(rem, 30 * 86400)
    dias, rem = divmod(rem, 86400)
    horas, rem = divmod(rem, 3600)
    minutos, _ = divmod(rem, 60)
    return anios, meses, dias, horas, minutos

def abrir_ventana_estadisticas(app):
    oscuro = bool(getattr(app, "var_modo_oscuro", None) and app.var_modo_oscuro.get())
    pal = obtener_paleta(oscuro)

    win = tk.Toplevel(app.root)
    win.title("📊 Estadísticas Avanzadas de la Biblioteca")
    win.geometry("720x640")
    win.configure(bg=pal["bg"])
    win.transient(app.root)

    frm = ttk.Frame(win, padding="14")
    frm.pack(fill=tk.BOTH, expand=True)

    txt = tk.Text(frm, wrap=tk.WORD, font=("Consolas", 10), bg=pal["panel"], fg=pal["fg"], relief=tk.FLAT, padx=12, pady=12)
    scroll = ttk.Scrollbar(frm, orient=tk.VERTICAL, command=txt.yview)
    txt.configure(yscrollcommand=scroll.set)
    txt.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
    scroll.pack(side=tk.RIGHT, fill=tk.Y)

    db_path = os.path.abspath(getattr(app.db, "db_path", "progreso_auditor.db"))
    total_archivos = 0
    total_bytes = 0
    bytes_con_dur = 0
    seg_exactos = 0.0
    count_con_dur = 0

    estados_cnt = Counter()
    bytes_danados = 0
    idiomas = Counter()
    resoluciones = Counter()
    extensiones = Counter()
    codecs_vid = Counter()
    carpetas_cnt = Counter()
    discos_stats = defaultdict(lambda: [0, 0, 0])  # [archivos, bytes, fallos]

    mas_pesado = ("", 0)
    mas_ligero = ("", float("inf"))

    try:
        conn = sqlite3.connect(db_path)
        cur = conn.cursor()
        cur.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='metadatos_media'")
        tiene_meta = cur.fetchone() is not None
        meta_map = {}
        if tiene_meta:
            for r_m, dur_m, res_m, langs_m in cur.execute("SELECT ruta, duracion, resolucion, idiomas FROM metadatos_media"):
                meta_map[r_m] = (dur_m or 0.0, res_m or "", langs_m or "")

        cur.execute("SELECT name FROM sqlite_master WHERE type='table' AND name != 'metadatos_media'")
        tbl_row = cur.fetchone()
        tbl_name = tbl_row[0] if tbl_row else "archivos_analizados"
        for ruta, tam, estado, detalle in cur.execute(f"SELECT ruta, tamano, estado, detalle FROM {tbl_name}"):
            total_archivos += 1
            t_b = tam or 0
            total_bytes += t_b
            est = estado or "OK"
            estados_cnt[est] += 1
            if est not in ("OK", "IGNORADO"):
                bytes_danados += t_b

            if t_b > mas_pesado[1]:
                mas_pesado = (ruta, t_b)
            if 0 < t_b < mas_ligero[1]:
                mas_ligero = (ruta, t_b)

            ext = os.path.splitext(ruta)[1].lower() or "sin_ext"
            extensiones[ext] += 1

            unidad = os.path.splitdrive(ruta)[0].upper() or "OTROS"
            discos_stats[unidad][0] += 1
            discos_stats[unidad][1] += t_b
            if est not in ("OK", "IGNORADO"):
                discos_stats[unidad][2] += 1

            carpeta_padre = os.path.basename(os.path.dirname(ruta))
            if carpeta_padre and len(carpeta_padre) > 2:
                carpetas_cnt[carpeta_padre] += 1

            dur_f = 0.0
            if ruta in meta_map:
                dur_f, res_str, langs_str = meta_map[ruta]
                if res_str:
                    resoluciones[res_str] += 1
                if langs_str:
                    for lg in langs_str.split(","):
                        if lg.strip():
                            idiomas[lg.strip().upper()] += 1

            if dur_f <= 0 and detalle:
                m_d = re.search(r"vs (?:vídeo|cabecera|Contenedor:) (\d+):(\d+)(?::(\d+))?", detalle)
                if m_d:
                    dur_f = (int(m_d.group(1))*3600 + int(m_d.group(2))*60 + int(m_d.group(3))) if m_d.group(3) else (int(m_d.group(1))*60 + int(m_d.group(2)))

            if dur_f > 0:
                seg_exactos += dur_f
                bytes_con_dur += t_b
                count_con_dur += 1

            nombre_low = os.path.basename(ruta).lower()
            for c_nom, c_pat in (("H.265 / HEVC", r"\b(x265|hevc|h265|h\.265)\b"), ("H.264 / AVC", r"\b(x264|avc|h264|h\.264)\b"), ("AV1", r"\bav1\b"), ("XviD / DivX", r"\b(xvid|divx)\b"), ("MPEG-2 (DVD)", r"\.vob$")):
                if re.search(c_pat, nombre_low):
                    codecs_vid[c_nom] += 1
                    break

            if ruta not in meta_map:
                for lg in re.findall(r"Audio \[([A-Z]{2,3})\]", detalle or ""):
                    idiomas[lg] += 1
                for cod, pat in (("SPA", r"\b(spa|castellano|esp|spanish)\b"), ("ENG", r"\b(eng|english|ing)\b"), ("JPN", r"\b(jpn|jap|japanese)\b"), ("LAT", r"\b(lat|latino)\b"), ("FRE", r"\b(fre|fra|french)\b"), ("ITA", r"\b(ita|italian)\b")):
                    if re.search(pat, nombre_low):
                        idiomas[cod] += 1
                m_res = re.search(r"\b(2160p|4k|1080p|720p|480p|576p)\b", nombre_low)
                if m_res:
                    resoluciones["2160p (4K)" if m_res.group(1) in ("2160p", "4k") else m_res.group(1)] += 1

        conn.close()
    except Exception as ex:
        txt.insert(tk.END, f"Error leyendo estadísticas: {ex}")
        return

    bytes_por_seg = (bytes_con_dur / seg_exactos) if (bytes_con_dur > 0 and seg_exactos > 0) else 350000.0
    seg_totales_est = seg_exactos + ((total_bytes - bytes_con_dur) / bytes_por_seg if total_bytes > bytes_con_dur else 0)
    a, m, d, h, mn = _desglosar_tiempo(seg_totales_est)
    a8, m8, d8, _, _ = _desglosar_tiempo(seg_totales_est * 3)

    ok_cnt = estados_cnt.get("OK", 0)
    err_cnt = sum(v for k, v in estados_cnt.items() if k not in ("OK", "IGNORADO"))
    ign_cnt = estados_cnt.get("IGNORADO", 0)
    pct_sano = (ok_cnt / total_archivos * 100.0) if total_archivos > 0 else 0.0
    tam_medio = (total_bytes / total_archivos) if total_archivos > 0 else 0

    lineas = [
        "================================================================",
        "            📊 ESTADÍSTICAS DE TU COLECCIÓN MULTIMEDIA          ",
        "================================================================",
        "",
        f"🎬 Archivos auditados:   {total_archivos:,}".replace(",", "."),
        f"💾 Espacio total:        {formatear_tamano(total_bytes)} (Media: {formatear_tamano(tam_medio)}/archivo)",
        f"🩺 Salud de biblioteca:  {pct_sano:.2f}% Sanos ({ok_cnt:,} OK | {err_cnt:,} Con fallos | {ign_cnt:,} Ignorados)".replace(",", "."),
        f"⚠️ Espacio con fallos:   {formatear_tamano(bytes_danados)}",
        "",
        "⏱️ TIEMPO TOTAL DE VISIONADO (24/7 sin dormir):",
        f"   👉 {a} año(s), {m} mes(es), {d} día(s), {h} hora(s) y {mn} min ({int(seg_totales_est // 3600):,} horas)".replace(",", "."),
        f"🍿 A ritmo intensivo (8h/día): {a8} año(s), {m8} mes(es) y {d8} día(s)",
        "",
        "💽 DESGLOSE POR UNIDAD / DISCO:"
    ]

    for u_nom in sorted(discos_stats.keys()):
        u_cnt, u_byt, u_err = discos_stats[u_nom]
        lineas.append(f"   • {u_nom:<4} -> {u_cnt:>7,} vídeos | {formatear_tamano(u_byt):>10} | {u_err:>3} con fallos".replace(",", "."))

    lineas.extend(["", "📦 TOP 5 CONTENEDORES / FORMATOS:"])
    for idx, (ext_k, cnt) in enumerate(extensiones.most_common(5), 1):
        pct_e = (cnt / total_archivos * 100.0) if total_archivos > 0 else 0.0
        lineas.append(f"   {idx}. {ext_k:<10} -> {cnt:>7,} archivo(s) ({pct_e:.1f}%)".replace(",", "."))

    if codecs_vid:
        lineas.extend(["", "🎞️ TOP 5 CÓDECS DE VÍDEO DETECTADOS:"])
        for idx, (ck, cnt) in enumerate(codecs_vid.most_common(5), 1):
            lineas.append(f"   {idx}. {ck:<14} -> {cnt:>7,} archivo(s)".replace(",", "."))

    if idiomas:
        lineas.extend(["", "🗣️ TOP 5 IDIOMAS DETECTADOS:"])
        for idx, (lang, cnt) in enumerate(idiomas.most_common(5), 1):
            lineas.append(f"   {idx}. {lang:<10} -> {cnt:>7,} archivo(s)".replace(",", "."))

    if resoluciones:
        lineas.extend(["", "🖥️ TOP 5 RESOLUCIONES DETECTADAS:"])
        for idx, (res_k, cnt) in enumerate(resoluciones.most_common(5), 1):
            lineas.append(f"   {idx}. {res_k:<14} -> {cnt:>7,} archivo(s)".replace(",", "."))

    if carpetas_cnt:
        lineas.extend(["", "📁 TOP 5 CARPETAS / TEMPORADAS CON MÁS ARCHIVOS:"])
        for idx, (carp, cnt) in enumerate(carpetas_cnt.most_common(5), 1):
            lineas.append(f"   {idx}. {carp[:38]:<38} -> {cnt:,} archivos".replace(",", "."))

    if mas_pesado[0]:
        lineas.extend([
            "",
            "🏆 RÉCORDS DE LA BIBLIOTECA:",
            f"   • Más pesado: {formatear_tamano(mas_pesado[1])} -> {os.path.basename(mas_pesado[0])}",
            f"   • Más ligero: {formatear_tamano(mas_ligero[1])} -> {os.path.basename(mas_ligero[0])}"
        ])

    txt.insert(tk.END, "\n".join(lineas))
    txt.config(state=tk.DISABLED)

    btn_b = ttk.Frame(win, padding=(14, 0, 14, 10))
    btn_b.pack(fill=tk.X)
    ttk.Button(btn_b, text="📋 Copiar estadísticas", command=lambda: (app.root.clipboard_clear(), app.root.clipboard_append("\n".join(lineas)))).pack(side=tk.LEFT)
    ttk.Button(btn_b, text="Cerrar", command=win.destroy).pack(side=tk.RIGHT)
