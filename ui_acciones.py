import json
import os
import subprocess
import threading
from tkinter import messagebox
from config_db import censurar_ruta
from motor_ffmpeg import analizar_video_individual, obtener_duracion_stream, preparar_datos_ondas, subprocess_flags
from ui_overlay import actualizar_overlay, mostrar_overlay, ocultar_overlay
from ventanas_ui import abrir_ventana_ondas

def lanzar_ondas_hilo(app, videos):
    mostrar_overlay(app, "Generando grafica de ondas", f"Analizando {len(videos)} archivo(s)...")
    def _run():
        ignorar = bool(app.var_ignorar_micro.get())
        res_ondas, ancho = preparar_datos_ondas(videos, ignorar, cb_progreso=lambda t: actualizar_overlay(app, t))
        ocultar_overlay(app)
        app.root.after(0, lambda: abrir_ventana_ondas(app, res_ondas, ancho))
    threading.Thread(target=_run, daemon=True).start()

def lanzar_reanalisis_hilo(app, items):
    mostrar_overlay(app, "Reanalizando seleccionados", f"Procesando {len(items)} archivo(s)...")
    def _run():
        pct = -1 if app.var_porcentaje.get() == "Turbo" else int(app.var_porcentaje.get())
        seg = int(app.var_segundos.get())
        hw = None if app.var_hwaccel.get() == "none" else app.var_hwaccel.get()
        ign = bool(app.var_ignorar_micro.get())
        rep = 0
        for iid, ruta in items:
            actualizar_overlay(app, f"Analizando {os.path.basename(ruta)}...")
            if not os.path.exists(ruta):
                app.db.eliminar_registro(ruta)
                app.root.after(0, lambda i=iid: app.tree.delete(i))
                rep += 1
                continue
            tam = os.path.getsize(ruta) if os.path.exists(ruta) else -1
            res = analizar_video_individual(ruta, tam, pct, seg, hw, ign, threading.Event())
            if res:
                _, tam, est, det = res
                app.db.guardar_resultado(ruta, tam, est, det)
                if est in ("OK", "IGNORADO"):
                    rep += 1
                    app.root.after(0, lambda i=iid: app.tree.delete(i))
                else:
                    app.root.after(0, lambda i=iid, e=est, r=censurar_ruta(ruta), d=det: app.tree.item(i, values=(e, r, d)))
        ocultar_overlay(app)
        app.actualizar_estado_ui(f"Reanalisis completado: {rep}/{len(items)} reparados.")
    threading.Thread(target=_run, daemon=True).start()

def lanzar_recorte_hilo(app, rutas):
    mostrar_overlay(app, "Recortando video sobrante", f"Analizando {len(rutas)} archivo(s)...")
    def _run():
        rec = 0
        try:
            for ruta_video in rutas:
                nombre = os.path.basename(ruta_video)
                res = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration:stream=codec_type,duration:stream_tags=DURATION", "-of", "json", ruta_video], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=20, creationflags=subprocess_flags())
                datos = json.loads(res.stdout or "{}")
                dur_vid = float(datos.get("format", {}).get("duration", 0))
                audios = [s for s in datos.get("streams", list()) if s.get("codec_type") == "audio"]
                durs_a = [obtener_duracion_stream(a) for a in audios if obtener_duracion_stream(a) > 0]
                if not durs_a or dur_vid <= 0:
                    continue
                fin_audio, min_audio = max(durs_a), min(durs_a)
                if (dur_vid - fin_audio) <= 5:
                    if (dur_vid - min_audio) > 5 and len(rutas) == 1:
                        resp = [False]
                        ev = threading.Event()
                        mc, sc = divmod(int(min_audio), 60)
                        mv, sv = divmod(int(dur_vid), 60)
                        def _ask():
                            resp[0] = messagebox.askyesno("Pista completa detectada", f"Una pista dura {mv}:{sv:02d} y la otra {mc}:{sc:02d}. Recortar todo a {mc}:{sc:02d}?")
                            ev.set()
                        app.root.after(0, _ask)
                        ev.wait()
                        if resp[0]:
                            fin_audio = min_audio
                        else:
                            continue
                    else:
                        if len(rutas) == 1:
                            app.root.after(0, lambda: messagebox.showinfo("Aviso", "Todas las pistas duran igual que el video."))
                        continue
                temp_out = os.path.join(os.path.dirname(ruta_video), f"TEMP_REC_{nombre}")
                actualizar_overlay(app, f"Recortando {nombre}...")
                cmd = ["ffmpeg", "-y", "-v", "error", "-i", ruta_video, "-t", str(fin_audio), "-map", "0", "-c", "copy", temp_out]
                r_ff = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=180, creationflags=subprocess_flags())
                if r_ff.returncode == 0 and os.path.exists(temp_out) and os.path.getsize(temp_out) > 1024:
                    os.remove(ruta_video)
                    os.rename(temp_out, ruta_video)
                    rec += 1
                elif os.path.exists(temp_out):
                    os.remove(temp_out)
        finally:
            ocultar_overlay(app)
        app.actualizar_estado_ui(f"Recorte finalizado: {rec}/{len(rutas)} archivo(s).")
    threading.Thread(target=_run, daemon=True).start()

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