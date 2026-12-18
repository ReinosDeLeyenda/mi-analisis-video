from ui_acciones_profunda import lanzar_reparacion_profunda_hilo
from utilidades_reparacion import _validar_y_reemplazar_con_bak, verificar_negro_desde
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from tkinter import messagebox
from config_db import (
    censurar_ruta,
    clasificar_severidad,
    formatear_duracion_columna,
    formatear_estado_visual,
    formatear_tamano,
)
from motor_ffmpeg import (
    analizar_video_individual,
    obtener_duracion_real_frames,
    obtener_duracion_stream,
    subprocess_flags,
)
from ui_overlay import actualizar_overlay, mostrar_overlay, ocultar_overlay


def lanzar_recorte_hilo(app, rutas):
    rutas = [r for r in (rutas or []) if r and os.path.exists(r)]
    if not rutas:
        messagebox.showwarning("Archivo no disponible", "Ninguno de los archivos seleccionados existe actualmente en el disco.")
        return
    mostrar_overlay(app, "Recortando video sobrante", f"Analizando {len(rutas)} archivo(s)...")
    def _run():
        rec = 0
        fallidos_profunda = list()
        recortados_ok = list()
        recortados_fail = list()
        omitidos_motivos = list()
        confirmar_lote = [None]
        try:
            for ruta_video in rutas:
                nombre = os.path.basename(ruta_video)
                res = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration:stream=codec_type,r_frame_rate,duration:stream_tags=DURATION", "-of", "json", ruta_video], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=20, creationflags=subprocess_flags())
                datos = json.loads(res.stdout or "{}")
                dur_vid = float(datos.get("format", {}).get("duration", 0))
                videos = [s for s in datos.get("streams", list()) if s.get("codec_type") == "video"]
                audios = [s for s in datos.get("streams", list()) if s.get("codec_type") == "audio"]
                dur_pista_v = obtener_duracion_stream(videos[0]) if videos else 0.0
                durs_a = [obtener_duracion_stream(a) for a in audios if obtener_duracion_stream(a) > 0]
                if not durs_a or dur_vid <= 0:
                    continue
                ya_confirmado_este = False
                fin_audio, min_audio = max(durs_a), min(durs_a)
                if 10 < dur_pista_v < (fin_audio - 10) and abs(dur_pista_v - min_audio) <= 12:
                    fin_audio = min_audio
                def _preguntar_corte(titulo, texto):
                    resp = [False]
                    ev = threading.Event()
                    def _ask():
                        resp[0] = messagebox.askyesno(titulo, texto)
                        ev.set()
                    app.root.after(0, _ask)
                    ev.wait()
                    return resp[0]

                if (dur_vid - fin_audio) > 5:
                    from motor_ffmpeg import obtener_duracion_real_frames
                    dur_fr_chk, _ = obtener_duracion_real_frames(ruta_video, videos[0].get("r_frame_rate", "25/1")) if videos else (0.0, 0)
                    if (10 < dur_pista_v <= (fin_audio + 5)) or (10 < dur_fr_chk <= (fin_audio + 2.5)):
                        es_negro, msg_vis = True, f"\n\n✅ La pista de vídeo ya termina en {int(dur_pista_v//60)}:{int(dur_pista_v%60):02d} (el exceso hasta {int(dur_vid//60)}:{int(dur_vid%60):02d} es segmento corrupto o cabecera falsa)."
                    else:
                        actualizar_overlay(app, f"Comprobando imagen post-audio en {nombre}...")
                        es_negro, msg_vis = verificar_negro_desde(ruta_video, fin_audio, dur_vid)
                    if not es_negro:
                        mc, sc = divmod(int(fin_audio), 60)
                        mv, sv = divmod(int(dur_vid), 60)
                        if not _preguntar_corte(
                            "🛑 NO RECORTAR - IMAGEN ACTIVA",
                            f"El audio de '{nombre}' acaba en {mc}:{sc:02d} pero el vídeo dura {mv}:{sv:02d}.{msg_vis}\n\n¿Aun así quieres destruir el tramo final recortando?"
                        ):
                            continue
                        ya_confirmado_este = True
                elif (dur_vid - fin_audio) <= 5:
                    if (dur_vid - min_audio) > 5:
                        actualizar_overlay(app, f"Comprobando pista de vídeo y contenido en {nombre}...")
                        if 10 < dur_pista_v <= (min_audio + 5):
                            es_negro, msg_vis = True, f"\n\n✅ La pista de vídeo ya termina en {int(dur_pista_v//60)}:{int(dur_pista_v%60):02d} (el exceso hasta {int(dur_vid//60)}:{int(dur_vid%60):02d} es solo una pista de audio secundaria estirada)."
                        else:
                            es_negro, msg_vis = verificar_negro_desde(ruta_video, min_audio, dur_vid)

                        mc, sc = divmod(int(min_audio), 60)
                        mv, sv = divmod(int(dur_vid), 60)
                        if es_negro:
                            if len(rutas) == 1 or confirmar_lote[0] is None:
                                resp_ok = _preguntar_corte(
                                    "Pista completa / Fin de vídeo detectado",
                                    f"En '{nombre}', una pista dura {mv}:{sv:02d} y la otra {mc}:{sc:02d}. ¿Recortar a {mc}:{sc:02d}?{msg_vis}" +
                                    ("\n\n(Se aplicará a los archivos seguros del lote seleccionado)" if len(rutas) > 1 else "")
                                )
                                if len(rutas) > 1:
                                    confirmar_lote[0] = resp_ok
                            else:
                                resp_ok = confirmar_lote[0]

                            if resp_ok:
                                fin_audio = min_audio
                                ya_confirmado_este = True
                            else:
                                omitidos_motivos.append(f"{nombre}: cancelado por el usuario")
                                continue
                        else:
                            if len(rutas) == 1:
                                if _preguntar_corte("🛑 NO RECORTAR - IMAGEN ACTIVA", f"Una pista dura {mv}:{sv:02d} y la otra {mc}:{sc:02d}. ¿Recortar todo a {mc}:{sc:02d}?{msg_vis}"):
                                    fin_audio = min_audio
                                    ya_confirmado_este = True
                                else:
                                    continue
                            else:
                                omitidos_motivos.append(f"{nombre}: tiene imagen activa tras {mc}:{sc:02d} (usa 'Pegar audio' de uno en uno)")
                                continue
                    else:
                        omitidos_motivos.append(f"{nombre}: todas las pistas duran igual que el vídeo ({int(dur_vid//60)}:{int(dur_vid%60):02d})")
                        continue

                mc_r, sc_r = divmod(int(fin_audio), 60)
                mv_r, sv_r = divmod(int(dur_vid), 60)
                if not ya_confirmado_este:
                    if len(rutas) == 1 or confirmar_lote[0] is None:
                        ok_corte_usr = _preguntar_corte(
                            "Confirmar recorte de vídeo",
                            f"¿Recortar '{nombre}' de {mv_r}:{sv_r:02d} a {mc_r}:{sc_r:02d}?\n\nSe conservarán idiomas, subtítulos y fuentes, y el original se guardará como .bak."
                        )
                        if len(rutas) > 1:
                            confirmar_lote[0] = ok_corte_usr
                    else:
                        ok_corte_usr = confirmar_lote[0]
                    if not ok_corte_usr:
                        omitidos_motivos.append(f"{nombre}: cancelado por el usuario")
                        continue

                temp_out = os.path.join(os.path.dirname(ruta_video), f"TEMP_REC_{nombre}")
                actualizar_overlay(app, f"Recortando {nombre}...")
                t_corte_str = str(max(1.0, fin_audio if (dur_pista_v > 10 and abs(dur_pista_v - fin_audio) <= 2.0) else (fin_audio - 0.5)))
                cmd = ["ffmpeg", "-y", "-v", "error", "-i", ruta_video, "-t", t_corte_str, "-map", "0:v", "-map", "0:a", "-map", "0:s?", "-map", "0:t?", "-map_metadata", "0", "-map_chapters", "0", "-c", "copy", temp_out]
                r_ff = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=180, creationflags=subprocess_flags())
                if r_ff.returncode != 0:
                    fps_v = videos[0].get("r_frame_rate", "25/1") if videos else "25/1"
                    if not fps_v or fps_v == "0/0":
                        fps_v = "25/1"
                    cmd_setts = ["ffmpeg", "-y", "-v", "error", "-fflags", "+genpts", "-i", ruta_video, "-t", t_corte_str, "-map", "0:v:0", "-map", "0:a?", "-map", "0:s?", "-map", "0:t?", "-map_metadata", "0", "-map_chapters", "0", "-c", "copy", "-bsf:v", f"setts=dts=N/({fps_v})/TB", temp_out]
                    r_ff = subprocess.run(cmd_setts, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=180, creationflags=subprocess_flags())

                exito_corte = False
                if r_ff.returncode == 0 and os.path.exists(temp_out) and os.path.getsize(temp_out) > 1024:
                    res_chk = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "default=noprint_wrappers=1:nokey=1", temp_out], capture_output=True, text=True, timeout=15, creationflags=subprocess_flags())
                    try:
                        nueva_dur = float((res_chk.stdout or "0").strip())
                    except ValueError:
                        nueva_dur = dur_vid
                    if nueva_dur > 0 and nueva_dur <= (fin_audio + 5):
                        ok_bak, _ = _validar_y_reemplazar_con_bak(ruta_video, temp_out, fin_audio)
                        if ok_bak:
                            rec += 1
                            exito_corte = True
                        actualizar_overlay(app, f"Verificando recorte en {nombre}...")
                        tam_nuevo = os.path.getsize(ruta_video)
                        pct_aud = -1 if app.var_porcentaje.get() in ("Fast", "Turbo") else int(app.var_porcentaje.get())
                        seg_aud = int(app.var_segundos.get())
                        hw_aud = None if app.var_hwaccel.get() == "none" else app.var_hwaccel.get()
                        ign_aud = bool(app.var_ignorar_micro.get())
                        res_re = analizar_video_individual(ruta_video, tam_nuevo, pct_aud, seg_aud, hw_aud, ign_aud, threading.Event())
                        if res_re:
                            _, t_re, est_re, det_re = res_re
                            app.db.guardar_resultado(ruta_video, t_re, est_re, det_re)
                            iids_match = [k for k, v in app.rutas_reales_tree.items() if v == ruta_video]
                            if est_re == "OK":
                                recortados_ok.append(nombre)
                                for i_m in iids_match:
                                    app.root.after(0, lambda i=i_m: app.tree.delete(i) if app.tree.exists(i) else None)
                            else:
                                recortados_fail.append(f"{nombre} (sigue con aviso: {det_re[:80]})")
                                for i_m in iids_match:
                                    app.root.after(0, lambda i=i_m, e=est_re, tm=t_re, r=censurar_ruta(ruta_video), d=det_re: app.tree.item(i, values=(formatear_estado_visual(e, d), formatear_tamano(tm), formatear_duracion_columna(d), r, d), tags=(clasificar_severidad(e, d),)) if app.tree.exists(i) else None)
                        else:
                            recortados_ok.append(nombre)

                if not exito_corte:
                    if os.path.exists(temp_out):
                        try:
                            time.sleep(0.4)
                            os.remove(temp_out)
                        except Exception:
                            pass
                    fallidos_profunda.append(ruta_video)
                    recortados_fail.append(nombre)
        finally:
            ocultar_overlay(app)
        app.actualizar_estado_ui(f"Recorte finalizado: {len(recortados_ok)}/{len(rutas)} archivo(s) OK.")
        if recortados_ok or recortados_fail:
            partes_msg = list()
            if recortados_ok:
                lista_ok = "\n".join(f"  • {n}" for n in recortados_ok[:15])
                if len(recortados_ok) > 15: lista_ok += f"\n  ... y {len(recortados_ok)-15} más."
                partes_msg.append(f"✅ Vídeo(s) recortado(s) exitosamente ({len(recortados_ok)}):\n{lista_ok}")
            if recortados_fail:
                lista_fail = "\n".join(f"  • {n}" for n in recortados_fail[:15])
                if len(recortados_fail) > 15: lista_fail += f"\n  ... y {len(recortados_fail)-15} más."
                partes_msg.append(f"❌ Ha fallado el intento de recortar ({len(recortados_fail)}):\n{lista_fail}")
            msg_resumen = "\n\n".join(partes_msg)
            app.root.after(0, lambda m=msg_resumen: messagebox.showinfo("Resultado del recorte", m))
        if omitidos_motivos:
            resumen_om = "\n".join(omitidos_motivos[:15])
            if len(omitidos_motivos) > 15: resumen_om += f"\n... y {len(omitidos_motivos)-15} más."
            app.root.after(0, lambda m=resumen_om: messagebox.showinfo("Archivos omitidos en el recorte", f"No se recortaron {len(omitidos_motivos)} archivo(s) por los siguientes motivos:\n\n{m}"))
        if fallidos_profunda:
            def _sugerir():
                if messagebox.askyesno(
                    "Recorte rápido insuficiente",
                    f"En {len(fallidos_profunda)} archivo(s) la duración sigue siendo errónea debido a marcas de tiempo o subtítulos corruptos.\n\n"
                    f"¿Quieres ejecutar ahora la Reparación Profunda (reconstrucción de flujo y subtítulos)?"
                ):
                    lanzar_reparacion_profunda_hilo(app, fallidos_profunda)
            app.root.after(0, _sugerir)
    threading.Thread(target=_run, daemon=True).start()
# === FIN ACCIÓN ===

def lanzar_remux_hilo(app, rutas):
    rutas = [r for r in (rutas or []) if r and os.path.exists(r)]
    if not rutas:
        messagebox.showwarning("Archivo no disponible", "Ninguno de los archivos seleccionados existe actualmente en el disco.")
        return

    # Filtrar archivos que solo tienen pista de audio incompleta (el remux no añade audio faltante)
    analizados_db = app.db.obtener_analizados()
    rutas_aptas = []
    omitidos_no_aplica = []
    for r_chk in rutas:
        reg = analizados_db.get(os.path.normpath(r_chk))
        det_l = (reg[2] if reg else "").lower()
        est_u = (reg[1] if reg else "").upper()
        solo_audio_corto = (
            ("incompleto" in det_l or "sin pista de audio" in det_l)
            and not any(k in det_l for k in ("ebml", "master element", "exceeds", "invalid", "error", "corrupt", "chapter track", "nal unit", "time_scale"))
            and est_u not in ("TIMEOUT_ESCANEO", "ERROR_LECTURA")
        )
        if solo_audio_corto:
            omitidos_no_aplica.append(os.path.basename(r_chk))
        else:
            rutas_aptas.append(r_chk)

    if omitidos_no_aplica:
        ej_om = "\n".join(f"  • {x}" for x in omitidos_no_aplica[:10])
        if len(omitidos_no_aplica) > 10:
            ej_om += f"\n  ... y {len(omitidos_no_aplica) - 10} más."
        if not rutas_aptas:
            messagebox.showinfo(
                "No requiere remux de contenedor",
                f"Los {len(omitidos_no_aplica)} archivo(s) seleccionado(s) solo tienen pistas de audio más cortas que el vídeo, pero su contenedor está sano:\n\n"
                f"{ej_om}\n\n"
                "El remux no añade audio faltante. Usa en su lugar:\n"
                "• 'Pegar audio' (si tiene otra pista completa)\n"
                "• 'Recortar video sobrante' (si el exceso es negro/créditos)\n"
                "• 'Comparar / Trasplantar pistas' (si tienes otra copia completa)"
            )
            return
        else:
            messagebox.showinfo(
                "Archivos omitidos (no requieren remux)",
                f"Se omitirán {len(omitidos_no_aplica)} archivo(s) que solo tienen audio incompleto (contenedor sano):\n\n{ej_om}"
            )

    rutas = rutas_aptas

    if not messagebox.askyesno(
        "Confirmar Remux Limpio (-c copy)",
        f"Se va a reempaquetar el contenedor de {len(rutas)} archivo(s) sin recodificar (-c copy), eliminando referencias rotas de capítulos QuickTime/MP4:\n\n"
        "• Se conservarán vídeo, audios, subtítulos y fuentes.\n"
        "• Cada original se guardará como .bak sin sobrescribir.\n\n"
        "¿Deseas continuar?"
    ):
        return

    mostrar_overlay(app, "Remuxeando contenedor limpio", f"Procesando {len(rutas)} archivo(s) (-c copy)...")
    def _run():
        ok_list, fail_list = [], []
        try:
            for ruta_video in rutas:
                nombre = os.path.basename(ruta_video)
                ext = os.path.splitext(nombre)[1] or ".mkv"
                temp_out = os.path.join(os.path.dirname(ruta_video), f"TEMP_REMUX_{os.path.splitext(nombre)[0]}{ext}")
                try:
                    actualizar_overlay(app, f"Remuxeando {nombre}...")
                    rp = subprocess.run(
                        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "default=noprint_wrappers=1:nokey=1", ruta_video],
                        capture_output=True, text=True, timeout=15, creationflags=subprocess_flags()
                    )
                    dur_orig = float((rp.stdout or "0").strip() or 0)

                    cmd = [
                        "ffmpeg", "-y", "-v", "error", "-i", ruta_video,
                        "-map", "0:v", "-map", "0:a?", "-map", "0:s?", "-map", "0:t?",
                        "-map_metadata", "0", "-map_chapters", "-1", "-c", "copy", temp_out
                    ]
                    res = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=None, creationflags=subprocess_flags())
                    if res.returncode == 0 and os.path.exists(temp_out):
                        ok_b, info_b = _validar_y_reemplazar_con_bak(ruta_video, temp_out, dur_orig)
                        if ok_b:
                            ok_list.append(nombre)
                            tam_n = os.path.getsize(ruta_video)
                            pct_a = -1 if app.var_porcentaje.get() in ("Fast", "Turbo") else int(app.var_porcentaje.get())
                            seg_a = int(app.var_segundos.get())
                            hw_a = None if app.var_hwaccel.get() == "none" else app.var_hwaccel.get()
                            ign_a = bool(app.var_ignorar_micro.get())
                            res_re = analizar_video_individual(ruta_video, tam_n, pct_a, seg_a, hw_a, ign_a, threading.Event())
                            if res_re:
                                _, t_re, est_re, det_re = res_re
                                app.db.guardar_resultado(ruta_video, t_re, est_re, det_re)
                                iids = [k for k, v in app.rutas_reales_tree.items() if v == ruta_video]
                                if est_re == "OK":
                                    for i_m in iids:
                                        app.root.after(0, lambda i=i_m: app.tree.delete(i) if app.tree.exists(i) else None)
                        else:
                            fail_list.append(f"{nombre}: {info_b}")
                    else:
                        err_t = (res.stderr or "Error FFmpeg")[:180]
                        fail_list.append(f"{nombre}: {err_t}")
                except Exception as ex_i:
                    fail_list.append(f"{nombre}: {str(ex_i)[:180]}")
                finally:
                    if os.path.exists(temp_out):
                        try: os.remove(temp_out)
                        except Exception: pass
        finally:
            ocultar_overlay(app)

        app.actualizar_estado_ui(f"Remux completado: {len(ok_list)}/{len(rutas)} archivo(s) OK.")
        if ok_list or fail_list:
            partes = []
            if ok_list:
                partes.append(f"✅ Remuxeados correctamente ({len(ok_list)}):\n" + "\n".join(f"  • {x}" for x in ok_list[:15]))
            if fail_list:
                partes.append(f"❌ Fallos al remuxear ({len(fail_list)}):\n" + "\n".join(f"  • {x}" for x in fail_list[:15]))
            app.root.after(0, lambda m="\n\n".join(partes): messagebox.showinfo("Resultado del Remux Limpio", m))

    threading.Thread(target=_run, daemon=True).start()
