import shutil
import time
import json
import os
import subprocess
import threading
from tkinter import messagebox
from config_db import censurar_ruta, clasificar_severidad, debe_ocultar_detalle, formatear_duracion_columna, formatear_estado_visual, formatear_tamano
from motor_ffmpeg import analizar_video_individual, obtener_duracion_stream, preparar_datos_ondas, subprocess_flags
from ui_overlay import actualizar_overlay, mostrar_overlay, ocultar_overlay
from ventanas_ui import abrir_ventana_ondas


# === INICIO ACCIÓN: lanzar_ondas_hilo ===
def lanzar_ondas_hilo(app, videos):
    mostrar_overlay(app, "Generando grafica de ondas", f"Analizando {len(videos)} archivo(s)...")
    def _run():
        ignorar = bool(app.var_ignorar_micro.get())
        res_ondas, ancho = preparar_datos_ondas(videos, ignorar, cb_progreso=lambda t: actualizar_overlay(app, t))
        ocultar_overlay(app)
        app.root.after(0, lambda: abrir_ventana_ondas(app, res_ondas, ancho))
    threading.Thread(target=_run, daemon=True).start()
# === FIN ACCIÓN ===



# === INICIO ACCIÓN: lanzar_reanalisis_hilo ===
def lanzar_reanalisis_hilo(app, items):
    mostrar_overlay(app, "Reanalizando seleccionados", f"Procesando {len(items)} archivo(s)...")
    def _run():
        pct = 10 if app.var_porcentaje.get() in ("Fast", "Turbo") else int(app.var_porcentaje.get())
        seg = int(app.var_segundos.get())
        hw = None if app.var_hwaccel.get() == "none" else app.var_hwaccel.get()
        ign = bool(app.var_ignorar_micro.get())
        rep = 0; no_disp = 0
        for iid, ruta in items:
            actualizar_overlay(app, f"Analizando {os.path.basename(ruta)}...")
            if not os.path.exists(ruta):
                app.db.eliminar_registro(ruta)
                app.root.after(0, lambda i=iid: app.tree.delete(i) if app.tree.exists(i) else None)
                rep += 1
                continue
            tam = os.path.getsize(ruta) if os.path.exists(ruta) else -1
            res = analizar_video_individual(ruta, tam, pct, seg, hw, ign, threading.Event())
            if res:
                _, tam, est, det = res
                app.db.guardar_resultado(ruta, tam, est, det)
                umbral_aud = int(str(app.var_umbral_audio.get()).replace("%", "") or 0)
                if est in ("OK", "IGNORADO") or debe_ocultar_detalle(det, ign, umbral_aud):
                    rep += 1
                    app.root.after(0, lambda i=iid: app.tree.delete(i) if app.tree.exists(i) else None)
                else:
                    app.root.after(0, lambda i=iid, e=est, r=censurar_ruta(ruta), d=det: app.tree.item(i, values=(formatear_estado_visual(e, d), formatear_tamano(tam), formatear_duracion_columna(d), r, d), tags=(clasificar_severidad(e, d),)))
        ocultar_overlay(app)
        app.actualizar_estado_ui(f"Reanalisis completado: {rep}/{len(items)} reparados.")
    threading.Thread(target=_run, daemon=True).start()
# === FIN ACCIÓN ===


def verificar_negro_desde(ruta_video, seg_corte, dur_total):
    tramo = dur_total - seg_corte
    if tramo < 5:
        return True, ""
    puntos = [seg_corte + tramo * 0.15, seg_corte + tramo * 0.50, seg_corte + tramo * 0.85]
    negros, validos = 0, 0
    for t_chk in puntos:
        if t_chk >= dur_total - 1:
            continue
        cmd = ["ffmpeg", "-v", "info", "-ss", f"{t_chk:.2f}", "-i", ruta_video, "-frames:v", "1", "-vf", "blackframe=amount=98:threshold=32", "-f", "null", "-"]
        try:
            res = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=12, creationflags=subprocess_flags())
            validos += 1
            if "pblack:" in (res.stderr or ""):
                negros += 1
        except Exception:
            pass
    m_c, s_c = divmod(int(seg_corte), 60)
    if validos > 0 and negros == validos:
        return True, f"\n\n✅ A partir de {m_c}:{s_c:02d} todo está en negro."
    return False, f"\n\n🛑 ¡PELIGRO! Después de {m_c}:{s_c:02d} HAY IMAGEN ACTIVA (no está en negro).\nSi recortas perderás contenido del episodio (usa 'Pegar audio' si tienes otra pista completa)."

# === INICIO ACCIÓN: lanzar_recorte_hilo ===
def lanzar_recorte_hilo(app, rutas):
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
                    if (10 < dur_pista_v <= (fin_audio + 5)) or (10 < dur_fr_chk <= (fin_audio + 12)):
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
                            else:
                                omitidos_motivos.append(f"{nombre}: cancelado por el usuario")
                                continue
                        else:
                            if len(rutas) == 1:
                                if _preguntar_corte("🛑 NO RECORTAR - IMAGEN ACTIVA", f"Una pista dura {mv}:{sv:02d} y la otra {mc}:{sc:02d}. ¿Recortar todo a {mc}:{sc:02d}?{msg_vis}"):
                                    fin_audio = min_audio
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



# === INICIO ACCIÓN: lanzar_pegar_audio_hilo ===
def lanzar_pegar_audio_hilo(app, ruta_video):
    mostrar_overlay(app, "Pegando pista de audio", f"Analizando pistas en {os.path.basename(ruta_video)}...")
    def _run():
        try:
            res = subprocess.run(
                ["ffprobe", "-v", "error", "-show_entries", "format=duration:stream=index,codec_type,codec_name,sample_rate,channels,duration:stream_tags=DURATION,language,title", "-of", "json", ruta_video],
                capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=20, creationflags=subprocess_flags()
            )
            datos = json.loads(res.stdout or "{}")
            dur_total = float(datos.get("format", {}).get("duration", 0))
            audios = [s for s in datos.get("streams", list()) if s.get("codec_type") == "audio"]

            if len(audios) < 2:
                ocultar_overlay(app)
                app.root.after(0, lambda: messagebox.showwarning("No compatible", "Este video necesita al menos 2 pistas de audio."))
                return

            dur_a1 = obtener_duracion_stream(audios[0])
            dur_a2 = obtener_duracion_stream(audios[1])

            if 0 < dur_a1 < (max(dur_total, dur_a2) - 3):
                pista_corta, pista_fuente, dur_corta = 0, 1, dur_a1
            elif 0 < dur_a2 < (max(dur_total, dur_a1) - 3):
                pista_corta, pista_fuente, dur_corta = 1, 0, dur_a2
            else:
                ocultar_overlay(app)
                app.root.after(0, lambda: messagebox.showinfo("Audio completo", "Ambas pistas de audio cubren ya practicamente todo el episodio."))
                return

            punto_corte = max(0.0, dur_corta - 1.0)
            sr = audios[pista_corta].get("sample_rate", "48000")
            canales = str(audios[pista_corta].get("channels", 2))
            layout = "stereo" if canales == "2" else "5.1"

            base, _ = os.path.splitext(ruta_video)
            salida = f"{base}_audio_reparado.mkv"

            actualizar_overlay(app, f"Uniendo Pista {pista_corta + 1} + Pista {pista_fuente + 1} desde {int(punto_corte//60)}:{int(punto_corte%60):02d}...")

            filtro = (
                f"[0:a:{pista_corta}]atrim=0:{punto_corte},asetpts=PTS-STARTPTS,aresample={sr}:async=1,aformat=channel_layouts={layout}[a1];"
                f"[0:a:{pista_fuente}]atrim=start={punto_corte},asetpts=PTS-STARTPTS,aresample={sr}:async=1,aformat=channel_layouts={layout}[a2];"
                f"[a1][a2]concat=n=2:v=0:a=1[aout]"
            )

            tags_corta = audios[pista_corta].get("tags", {})
            meta_args = list()
            if tags_corta.get("language"):
                meta_args.extend([f"-metadata:s:a:{pista_corta}", f"language={tags_corta['language']}"])
            if tags_corta.get("title"):
                meta_args.extend([f"-metadata:s:a:{pista_corta}", f"title={tags_corta['title']}"])

            if pista_corta == 0:
                map_args = ["-map", "0:v:0", "-map", "[aout]", "-map", "0:a:1", "-map", "0:s?", "-c:v", "copy", "-c:a:0", "ac3", "-b:a:0", "384k", "-c:a:1", "copy", "-c:s", "copy", "-disposition:a:0", "default"] + meta_args
            else:
                map_args = ["-map", "0:v:0", "-map", "0:a:0", "-map", "[aout]", "-map", "0:s?", "-c:v", "copy", "-c:a:0", "copy", "-c:a:1", "ac3", "-b:a:1", "384k", "-c:s", "copy", "-disposition:a:0", "default"] + meta_args

            cmd = ["ffmpeg", "-y", "-v", "error", "-i", ruta_video, "-filter_complex", filtro] + map_args + [salida]
            res_ff = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300, creationflags=subprocess_flags())
            ocultar_overlay(app)

            if res_ff.returncode == 0 and os.path.exists(salida):
                app.actualizar_estado_ui(f"Audio pegado correctamente: {os.path.basename(salida)}")
                app.root.after(0, lambda s=salida: messagebox.showinfo("Audio Reparado", f"Creado:\n{censurar_ruta(s)}"))
            else:
                err = (res_ff.stderr or "").strip()[:300]
                app.root.after(0, lambda e=err: messagebox.showerror("Error FFmpeg", f"No se pudo unir el audio:\n{e}"))
        except Exception as ex:
            ocultar_overlay(app)
            app.root.after(0, lambda e=str(ex): messagebox.showerror("Error", e))
    threading.Thread(target=_run, daemon=True).start()
# === FIN ACCIÓN ===


def _validar_y_reemplazar_con_bak(ruta_original, ruta_temp, dur_esperada=0.0):
    if not os.path.exists(ruta_temp) or os.path.getsize(ruta_temp) < 10240:
        return False, "El archivo generado no existe o está vacío."
    tam_orig = os.path.getsize(ruta_original) if os.path.exists(ruta_original) else 0
    tam_temp = os.path.getsize(ruta_temp)
    if tam_orig > 0 and tam_temp < (tam_orig * 0.25):
        return False, f"El archivo resultante es demasiado pequeño ({tam_temp} bytes vs {tam_orig} bytes)."

    res = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration:stream=codec_type", "-of", "json", ruta_temp],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=20, creationflags=subprocess_flags()
    )
    if res.returncode != 0:
        return False, "ffprobe no pudo validar la cabecera del archivo generado."
    try:
        info = json.loads(res.stdout or "{}")
        dur_nueva = float(info.get("format", {}).get("duration", 0))
        streams = info.get("streams", [])
        tiene_v = any(s.get("codec_type") == "video" for s in streams)
        if not tiene_v or dur_nueva <= 1.0:
            return False, "El archivo generado carece de pista de vídeo o duración válida."
        if dur_esperada > 15 and dur_nueva < (dur_esperada - 5.0):
            return False, f"Duración resultante ({dur_nueva:.1f}s) menor a la esperada ({dur_esperada:.1f}s)."
    except Exception as ex:
        return False, f"Error validando integridad: {ex}"

    ruta_bak = ruta_original + ".bak"
    if os.path.exists(ruta_bak):
        idx_bak = 1
        while os.path.exists(f"{ruta_original}.{idx_bak}.bak"):
            idx_bak += 1
        ruta_bak = f"{ruta_original}.{idx_bak}.bak"

    os.rename(ruta_original, ruta_bak)
    base_no_ext = os.path.splitext(ruta_original)[0]
    destino = base_no_ext + ".mkv" if ruta_temp.lower().endswith(".mkv") else ruta_original
    if os.path.exists(destino):
        candidato = f"{base_no_ext}_reparado.mkv"
        contador = 1
        while os.path.exists(candidato):
            candidato = f"{base_no_ext}_reparado_{contador}.mkv"
            contador += 1
        destino = candidato
    os.rename(ruta_temp, destino)
    return True, destino


# === INICIO ACCIÓN: lanzar_reparacion_profunda_hilo ===
def lanzar_reparacion_profunda_hilo(app, rutas):
    if not rutas:
        return
    ruta_mkvmerge = shutil.which("mkvmerge") or (os.path.join(os.path.dirname(os.path.abspath(__file__)), "mkvmerge.exe") if os.path.exists(os.path.join(os.path.dirname(os.path.abspath(__file__)), "mkvmerge.exe")) else None)
    motor_txt = "MKVToolNix (mkvmerge, B-frames 100% seguros)" if ruta_mkvmerge else "FFmpeg (Aviso: mkvmerge.exe no detectado en PATH)"

    if not messagebox.askyesno(
        "Confirmar Reparación Profunda",
        f"Se va a reconstruir el contenedor y marcas de tiempo de {len(rutas)} archivo(s).\n\n"
        f"• Motor: {motor_txt}\n"
        "• Se conservarán idiomas, subtítulos (incluidos PGS) y fuentes adjuntas.\n"
        "• Cada archivo original se conservará como copia de seguridad (.bak sin sobrescribir).\n\n"
        "¿Deseas continuar?"
    ):
        return

    mostrar_overlay(app, "Reparando videos muy rotos", f"Reconstruyendo contenedor ({len(rutas)} archivo)...")
    def _run():
        import tempfile
        reparados = 0
        fallos_rep = list()
        temp_dir = tempfile.gettempdir()
        try:
            for ruta_video in rutas:
                nombre = os.path.basename(ruta_video)
                actualizar_overlay(app, f"Analizando flujos de {nombre}...")

                res = subprocess.run(
                    ["ffprobe", "-v", "error", "-show_entries", "format=duration:stream=index,codec_type,codec_name,r_frame_rate,duration:stream_tags=DURATION,language,title", "-of", "json", ruta_video],
                    capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=25, creationflags=subprocess_flags()
                )
                datos = json.loads(res.stdout or "{}")
                streams = datos.get("streams", list())
                videos = [s for s in streams if s.get("codec_type") == "video"]
                audios = [s for s in streams if s.get("codec_type") == "audio"]
                subs = [s for s in streams if s.get("codec_type") == "subtitle"]

                if not videos:
                    fallos_rep.append(f"{nombre}: sin pista de vídeo")
                    continue

                v_codec = videos[0].get("codec_name", "h264")
                fps = videos[0].get("r_frame_rate", "24000/1001")
                if not fps or fps == "0/0":
                    fps = "24000/1001"

                dur_cont = float(datos.get("format", {}).get("duration", 0))
                durs_a = [obtener_duracion_stream(a) for a in audios if obtener_duracion_stream(a) > 0]
                dur_v_st = obtener_duracion_stream(videos[0])
                if dur_v_st > 10:
                    dur_obj = dur_v_st
                elif durs_a:
                    dur_obj = min(durs_a)
                else:
                    dur_obj = dur_cont

                ext_raw = {"hevc": ".hevc", "h265": ".hevc", "mpeg4": ".m4v", "mpeg2video": ".m2v"}.get(v_codec, ".h264")
                pid = os.getpid()
                raw_v = os.path.join(temp_dir, f"rep_raw_{pid}{ext_raw}")
                tmp_out = os.path.join(os.path.dirname(ruta_video), f"TEMP_REPARADO_{os.path.splitext(nombre)[0]}.mkv")

                for p_clean in (raw_v, tmp_out):
                    if os.path.exists(p_clean):
                        try: os.remove(p_clean)
                        except Exception: pass

                # 1. Extraer flujo crudo de vídeo
                actualizar_overlay(app, f"[1/2] Extrayendo flujo crudo ({v_codec}) de {nombre}...")
                r1 = subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", ruta_video, "-map", "0:v:0", "-c:v", "copy", raw_v], capture_output=True, text=True, timeout=180, creationflags=subprocess_flags())
                if r1.returncode != 0 or not os.path.exists(raw_v):
                    fallos_rep.append(f"{nombre}: fallo extrayendo flujo {v_codec}")
                    continue

                exito_mux = False
                if ruta_mkvmerge:
                    # 2A. Reconstrucción óptima con mkvmerge (calcula PTS y DTS reales de B-frames y conserva todo del original con -D)
                    actualizar_overlay(app, f"[2/2] Reconstruyendo con mkvmerge ({fps}p) {nombre}...")
                    cmd_mkv = [ruta_mkvmerge, "-o", tmp_out, "--default-duration", f"0:{fps}p", raw_v, "-D", ruta_video]
                    if dur_obj > 10 and dur_cont > (dur_obj + 5):
                        h_c, rem_c = divmod(int(dur_obj), 3600)
                        m_c, s_c = divmod(rem_c, 60)
                        cmd_mkv.extend(["--split", f"parts:00:00:00-{h_c:02d}:{m_c:02d}:{s_c:02d}"])
                    r_mkv = subprocess.run(cmd_mkv, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=240, creationflags=subprocess_flags())
                    if os.path.exists(raw_v):
                        try: os.remove(raw_v)
                        except Exception: pass
                    # mkvmerge devuelve 0 (OK) o 1 (warnings benignos)
                    if r_mkv.returncode in (0, 1) and os.path.exists(tmp_out):
                        exito_mux = True
                    else:
                        err_m = (r_mkv.stdout or r_mkv.stderr or "Error mkvmerge")[:200]
                        fallos_rep.append(f"{nombre}: {err_m}")
                else:
                    # 2B. Respaldo con FFmpeg si mkvmerge no está disponible
                    actualizar_overlay(app, f"[2/2] Reconstruyendo con FFmpeg {nombre}...")
                    bsf_ts = f"setts=dts=N/({fps})/TB"
                    cmd_ff = ["ffmpeg", "-y", "-v", "error", "-fflags", "+genpts", "-r", fps, "-i", raw_v, "-i", ruta_video, "-map", "0:v:0", "-map", "1:a?", "-map", "1:s?", "-map", "1:t?", "-map_metadata", "1", "-map_chapters", "1", "-c", "copy", "-bsf:v", bsf_ts]
                    if dur_obj > 10:
                        cmd_ff.extend(["-t", f"{dur_obj:.2f}"])
                    cmd_ff.append(tmp_out)
                    r_ff = subprocess.run(cmd_ff, capture_output=True, text=True, timeout=240, creationflags=subprocess_flags())
                    if os.path.exists(raw_v):
                        try: os.remove(raw_v)
                        except Exception: pass
                    if r_ff.returncode == 0 and os.path.exists(tmp_out):
                        exito_mux = True
                    else:
                        fallos_rep.append(f"{nombre}: error empaquetando con FFmpeg")

                if exito_mux:
                    ok_val, info_val = _validar_y_reemplazar_con_bak(ruta_video, tmp_out, dur_obj)
                    if ok_val:
                        reparados += 1
                    else:
                        if os.path.exists(tmp_out):
                            try: os.remove(tmp_out)
                            except Exception: pass
                        fallos_rep.append(f"{nombre}: {info_val}")
                elif os.path.exists(tmp_out):
                    try: os.remove(tmp_out)
                    except Exception: pass
        finally:
            ocultar_overlay(app)

        app.actualizar_estado_ui(f"Reparación profunda completada: {reparados}/{len(rutas)} archivo(s) reconstruidos.")
        if reparados > 0 or fallos_rep:
            resumen = f"✅ Reconstruidos con éxito: {reparados} archivo(s) (originales guardados como .bak)."
            if fallos_rep:
                resumen += "\n\n❌ No se pudieron reconstruir:\n" + "\n".join(f"  • {x}" for x in fallos_rep[:10])
            app.root.after(0, lambda m=resumen: messagebox.showinfo("Resultado de Reparación Profunda", m))
    threading.Thread(target=_run, daemon=True).start()
# === FIN ACCIÓN ===


# === INICIO ACCIÓN: lanzar_comparar_eliminar_pistas_hilo ===
def lanzar_comparar_eliminar_pistas_hilo(app, ruta_video):
    from config_db import fmt_hms
    from motor_ffmpeg import analizar_pistas_duplicadas_vocal
    nombre = os.path.basename(ruta_video)
    n_muestras = int(app.config.get("muestras_vocales", 5) or 5)
    mostrar_overlay(app, "Analizando similitud vocal de pistas", f"Extrayendo {n_muestras} muestras vocales (300-3400 Hz) en {nombre}...")

    def _run():
        try:
            res = analizar_pistas_duplicadas_vocal(ruta_video, n_muestras)
            ocultar_overlay(app)
            pistas = res.get("pistas", [])
            comps = res.get("comparativas", [])
            cands = res.get("candidatas_borrar", [])

            if len(pistas) < 2:
                app.root.after(0, lambda: messagebox.showinfo("Audio único", "Este archivo tiene menos de 2 pistas de audio."))
                return

            lineas = [f"Archivo: {nombre}", f"Muestras vocales analizadas: {n_muestras} tramos por pista\n", "=== PISTAS DETECTADAS ==="]
            for p in pistas:
                tit = f" ({p['title']})" if p["title"] else ""
                lineas.append(f"  Audio #{p['idx']+1} [0:a:{p['idx']}]: {p['codec']} {p['ch']}ch | Idioma: {p['lang']}{tit} | Duración real: {fmt_hms(p['dur'])}")

            lineas.append("\n=== SIMILITUD VOCAL (300 Hz - 3400 Hz) ===")
            for i, j, sim in comps:
                etq = "🔴 COPIA IDÉNTICA" if sim >= 92.0 else ("🟡 MISMO IDIOMA" if sim >= 80.0 else "🟢 DISTINTO IDIOMA")
                lineas.append(f"  Audio #{i+1} vs Audio #{j+1}: {sim:5.1f}% -> {etq}")

            informe = "\n".join(lineas)

            if cands:
                idx_mala, idx_buena, sim_c = cands[0]
                def _preguntar_borrar():
                    msg = (
                        f"{informe}\n\n"
                        f"💡 RECOMENDACIÓN AUTOMÁTICA:\n"
                        f"La pista Audio #{idx_mala+1} ({pistas[idx_mala]['lang']}, {fmt_hms(pistas[idx_mala]['dur'])}) es una copia duplicada ({sim_c:.1f}%) de Audio #{idx_buena+1} ({pistas[idx_buena]['lang']}, {fmt_hms(pistas[idx_buena]['dur'])}).\n\n"
                        f"¿Quieres ELIMINAR la pista duplicada incompleta (Audio #{idx_mala+1}) ahora mismo sin recodificar?"
                    )
                    if messagebox.askyesno("Pista Duplicada Rota Detectada", msg):
                        _ejecutar_borrado_pista(app, ruta_video, idx_mala)
                app.root.after(0, _preguntar_borrar)
            else:
                app.root.after(0, lambda: messagebox.showinfo("Análisis Vocal de Pistas", informe))
        except Exception as ex:
            ocultar_overlay(app)
            app.root.after(0, lambda e=str(ex): messagebox.showerror("Error en análisis vocal", str(e)))

    threading.Thread(target=_run, daemon=True).start()
# === FIN ACCIÓN ===


def _ejecutar_borrado_pista(app, ruta_video, idx_a_borrar):
    nombre = os.path.basename(ruta_video)
    mostrar_overlay(app, "Eliminando pista duplicada", f"Eliminando Audio #{idx_a_borrar+1} de {nombre} (-c copy)...")
    def _worker():
        temp_out = os.path.join(os.path.dirname(ruta_video), f"TEMP_DELA_{nombre}")
        cmd = ["ffmpeg", "-y", "-v", "error", "-i", ruta_video, "-map", "0", "-map", f"-0:a:{idx_a_borrar}", "-c", "copy", temp_out]
        res = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300, creationflags=subprocess_flags())
        ocultar_overlay(app)
        if res.returncode == 0 and os.path.exists(temp_out):
            try:
                ok_b, info_b = _validar_y_reemplazar_con_bak(ruta_video, temp_out, 0.0)
                if ok_b:
                    app.root.after(0, lambda: messagebox.showinfo("Pista Eliminada", f"Se ha eliminado correctamente la pista duplicada Audio #{idx_a_borrar+1} (original guardado como .bak).\n\nSe reanalizará el archivo ahora."))
                    lanzar_reanalisis_hilo(app, [(k, v) for k, v in app.rutas_reales_tree.items() if v == ruta_video])
                else:
                    if os.path.exists(temp_out):
                        try: os.remove(temp_out)
                        except Exception: pass
                    app.root.after(0, lambda e=info_b: messagebox.showerror("Validación fallida", f"No se reemplazó el archivo:\n{e}"))
            except Exception as ex:
                app.root.after(0, lambda e=str(ex): messagebox.showerror("Error al reemplazar archivo", str(e)))
        else:
            if os.path.exists(temp_out):
                try:
                    time.sleep(0.4)
                    os.remove(temp_out)
                except Exception:
                    pass
            err_t = (res.stderr or "Error desconocido")[:300]
            app.root.after(0, lambda: messagebox.showerror("Error FFmpeg", f"No se pudo eliminar la pista:\n{err_t}"))
    threading.Thread(target=_worker, daemon=True).start()