from ui_ventana_principal import construir_ventana_principal
import ui_tabla
import queue
from updater import buscar_actualizaciones
from ui_estadisticas import abrir_ventana_estadisticas
from ventanas_ui import abrir_ventana_configuracion
import concurrent.futures, csv, os, string, subprocess, threading, tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
try:
    from tkinterdnd2 import DND_FILES, TkinterDnD
    HAS_DND = True
except ImportError:
    HAS_DND = False

from config_db import EXTENSIONES, GestorPersistencia, censurar_ruta, debe_ocultar_detalle, formatear_duracion_columna, formatear_tamano
from ffmpeg_setup import asegurar_ffmpeg_en_path, ffmpeg_disponible, verificar_o_descargar_ffmpeg
from motor_ffmpeg import analizar_video_individual
from ui_acciones import lanzar_comparar_eliminar_pistas_hilo, lanzar_ondas_hilo, lanzar_pegar_audio_hilo, lanzar_reanalisis_hilo, lanzar_recorte_hilo, lanzar_reparacion_profunda_hilo
from ui_overlay import ToolTip, recargar_tabla
from ui_tray import minimizar_a_tray
from ui_tema import aplicar_tema
from ventanas_ui import abrir_ventana_diagnostico

class VideoAuditorApp:
    def __init__(self, root):
        self.root = root
        self.root.protocol("WM_DELETE_WINDOW", self.al_cerrar_ventana)
        self.root.title("Auditor de Videos Corruptos (GPU + Multihilo)")
        self.root.geometry("1040x680")
        self.db = GestorPersistencia()
        self.escaneando = False
        self.stop_event = threading.Event()
        self.rutas, self.ondas_imagenes, self.rutas_reales_tree = [], [], {}
        self.config = self.db.cargar_config()
        self.crear_interfaz()
        self.restaurar_estado_ui()
        asegurar_ffmpeg_en_path()
        self.root.after(300, lambda: verificar_o_descargar_ffmpeg(self))
        if self.var_auto_update.get():
            self.root.after(1500, lambda: buscar_actualizaciones(self, silencioso=True))

    def safe_after(self, ms, func):
        if self.stop_event.is_set(): return
        try:
            self.root.after(ms, func)
        except RuntimeError:
            pass

    def crear_interfaz(self):
        construir_ventana_principal(self)

    def ordenar_columna(self, col, reverso):
        def _clave(iid):
            if col == "tamano":
                txt = self.tree.set(iid, col)
                try:
                    num, unit = txt.split()
                    mult = {"B": 1, "KB": 1024, "MB": 1024**2, "GB": 1024**3}.get(unit, 1)
                    return float(num) * mult
                except Exception:
                    return -1.0
            if col == "duracion":
                txt = self.tree.set(iid, col)
                import re
                m_p = re.search(r"-([\d\.]+)%", txt)
                return float(m_p.group(1)) if m_p else -1.0
            return self.tree.set(iid, col).lower()

        items = [( _clave(iid), iid ) for iid in self.tree.get_children("")]
        items.sort(reverse=reverso)
        for idx, (_, iid) in enumerate(items):
            self.tree.move(iid, "", idx)
        self.tree.heading(col, command=lambda: self.ordenar_columna(col, not reverso))

    def _ruta_fila(self, iid):
        return os.path.normpath(self.rutas_reales_tree.get(iid, self.tree.item(iid, "values")[1]))

    def _ruta_sel(self):
        s = self.tree.selection()
        return self._ruta_fila(s[0]) if s else None

    def alternar_modo_oscuro(self):
        self.var_modo_oscuro.set(not self.var_modo_oscuro.get())
        aplicar_tema(self)
        self.guardar_config_actual()

    def restaurar_estado_ui(self):
        self.rutas = list(self.config.get("rutas", []))
        for r in self.rutas: self.listbox_rutas.insert(tk.END, r)
        val_p = self.config.get("porcentaje", "Fast"); self.var_porcentaje.set("Fast" if str(val_p) in ("-1", "Turbo", "Fast") else str(val_p))
        self.var_segundos.set(str(self.config.get("segundos", 2)))
        self.var_hwaccel.set(self.config.get("hwaccel", "auto"))
        self.var_hilos.set(str(self.config.get("hilos", 4)))
        self.var_ignorar_micro.set(bool(self.config.get("ignorar_microerrores", True)))
        self.var_umbral_audio.set(f"{int(self.config.get('umbral_audio_pct', 0))}%")
        self.var_auto_update.set(bool(self.config.get("auto_update", True)))
        self.var_pct_vocal.set(f"{int(self.config.get('pct_vocal', 20))}%")
        self.var_modo_oscuro.set(bool(self.config.get("modo_oscuro", False)))
        aplicar_tema(self)
        recargar_tabla(self)

    def guardar_config_actual(self):
        self.config.update({"rutas": self.rutas, "porcentaje": self.var_porcentaje.get(), "segundos": int(self.var_segundos.get()), "hwaccel": self.var_hwaccel.get(), "hilos": int(self.var_hilos.get()), "ignorar_microerrores": bool(self.var_ignorar_micro.get()), "umbral_audio_pct": int(str(self.var_umbral_audio.get()).replace("%", "") or 0), "auto_update": bool(self.var_auto_update.get()), "pct_vocal": int(str(self.var_pct_vocal.get()).replace("%", "") or 20), "modo_oscuro": bool(self.var_modo_oscuro.get())})
        self.db.guardar_config(self.config)

    def agregar_ruta(self):
        c = filedialog.askdirectory()
        if c and os.path.normpath(c) not in self.rutas:
            self.rutas.append(os.path.normpath(c))
            self.listbox_rutas.insert(tk.END, os.path.normpath(c))
            self.guardar_config_actual()

    def agregar_todos_los_discos(self):
        for l in string.ascii_uppercase:
            u = f"{l}:\\"
            if l != "C" and os.path.exists(u) and u not in self.rutas:
                self.rutas.append(u)
                self.listbox_rutas.insert(tk.END, u)
        self.guardar_config_actual()

    def quitar_ruta(self):
        for idx in reversed(list(self.listbox_rutas.curselection())):
            self.rutas.remove(self.listbox_rutas.get(idx))
            self.listbox_rutas.delete(idx)
        self.guardar_config_actual()

    def al_soltar_archivos(self, event):
        vids = [os.path.normpath(e) for e in self.root.tk.splitlist(event.data) if os.path.isfile(e) and Path(e).suffix.lower() in EXTENSIONES]
        if vids: lanzar_ondas_hilo(self, vids)

    def iniciar_escaneo(self):
        if not ffmpeg_disponible():
            verificar_o_descargar_ffmpeg(self, al_terminar_ok=self.iniciar_escaneo)
            return
        if not self.rutas: return
        self.guardar_config_actual()
        self.escaneando = True
        self.stop_event.clear()
        self.btn_iniciar.config(state=tk.DISABLED, text="🟢 Escaneando...", style="Green.TButton")
        self.btn_detener.config(state=tk.NORMAL, text="🔴 Pausar / Detener", style="Red.TButton")
        threading.Thread(target=self._hilo_escaneo, daemon=True).start()

    def detener_escaneo(self):
        self.stop_event.set()
        self.btn_detener.config(state=tk.DISABLED)

    def borrar_progreso(self):
        if messagebox.askyesno("Confirmar", "Borrar historial?"):
            self.db.borrar_todo()
            self.var_auto_update.set(bool(self.config.get("auto_update", True)))
        self.var_pct_vocal.set(f"{int(self.config.get('pct_vocal', 20))}%")
        self.var_modo_oscuro.set(bool(self.config.get("modo_oscuro", False)))
        aplicar_tema(self)
        recargar_tabla(self)

    def _hilo_escaneo(self):
        prev = self.db.obtener_analizados()
        pend, salt = [], 0
        c_ign_walk = [os.path.normcase(os.path.normpath(x)) for x in self.config.get("carpetas_ignoradas", list())]
        for rb in self.rutas:
            rb_nc = os.path.normcase(os.path.normpath(rb))
            if any(rb_nc == ig or rb_nc.startswith(ig + os.sep) for ig in c_ign_walk):
                continue
            for rd, dirs, files in os.walk(rb):
                if self.stop_event.is_set(): break
                dirs[:] = [
                    d for d in dirs
                    if not d.startswith("$") and d not in ("System Volume Information", "Windows")
                    and not any(
                        os.path.normcase(os.path.normpath(os.path.join(rd, d))) == ig
                        or os.path.normcase(os.path.normpath(os.path.join(rd, d))).startswith(ig + os.sep)
                        for ig in c_ign_walk
                    )
                ]
                for f in files:
                    if Path(f).suffix.lower() in EXTENSIONES:
                        fp = os.path.normpath(os.path.join(rd, f))
                        tam = os.path.getsize(fp) if os.path.exists(fp) else -1
                        if fp in prev and prev[fp][0] == tam: salt += 1
                        else: pend.append((fp, tam))
        if not pend:
            self.safe_after(0, lambda: (self.btn_iniciar.config(state=tk.NORMAL, text="▶️ Iniciar / Reanudar", style="TButton"), self.btn_detener.config(state=tk.DISABLED, text="⏸️ Pausar / Detener", style="TButton"), self.var_estado.set(f"Al dia ({salt} saltados).")))
            return
        self.safe_after(0, lambda: self.progress.config(maximum=len(pend), value=0))
        pct, seg, hw, ign = (-1 if self.var_porcentaje.get() in ("Fast", "Turbo") else int(self.var_porcentaje.get())), int(self.var_segundos.get()), None if self.var_hwaccel.get() == "none" else self.var_hwaccel.get(), bool(self.var_ignorar_micro.get())
        umb_a = int(str(self.var_umbral_audio.get()).replace("%", "") or 0)
        c_ign_nc = [os.path.normcase(os.path.normpath(x)) for x in self.config.get("carpetas_ignoradas", list())]
        fallos_viejos = sum(1 for k, v in prev.items() if v[1] not in ("OK", "IGNORADO") and not any(os.path.normcase(os.path.normpath(k)).startswith(d + os.sep) for d in c_ign_nc) and not debe_ocultar_detalle(v[2], ign, umb_a))
        ignorados_tot = sum(1 for v in prev.values() if v[1] == "IGNORADO")
        analizados_base = len(prev)


        comp, err = 0, 0
        ex = concurrent.futures.ThreadPoolExecutor(max_workers=int(self.var_hilos.get()))
        try:
            futs = {ex.submit(analizar_video_individual, r, t, pct, seg, hw, ign, self.stop_event): r for r, t in pend}
            for fut in concurrent.futures.as_completed(futs):
                if self.stop_event.is_set():
                    ex.shutdown(wait=False, cancel_futures=True)
                    break
                ruta_fut = futs[fut]
                try:
                    res = fut.result()
                except subprocess.TimeoutExpired:
                    tam_f = os.path.getsize(ruta_fut) if os.path.exists(ruta_fut) else -1
                    res = (ruta_fut, tam_f, "TIMEOUT_ESCANEO", "Tiempo de espera agotado (TimeoutExpired) al analizar")
                except Exception as ex_fut:
                    tam_f = os.path.getsize(ruta_fut) if os.path.exists(ruta_fut) else -1
                    res = (ruta_fut, tam_f, "ERROR_LECTURA", f"Error inesperado: {str(ex_fut)[:200]}")
                if not res: continue
                r_res, t_res, est, det = res
                if r_res in prev:
                    if prev[r_res][1] == "IGNORADO": ignorados_tot = max(0, ignorados_tot - 1)
                    elif prev[r_res][1] not in ("OK", "IGNORADO"): fallos_viejos = max(0, fallos_viejos - 1)
                else:
                    analizados_base += 1

                self.db.guardar_resultado(r_res, t_res, est, det)
                comp += 1
                if est not in ("OK", "IGNORADO") and not debe_ocultar_detalle(det, ign, umb_a):
                    err += 1
                    self.safe_after(0, lambda e=est, r=r_res, d=det: self.rutas_reales_tree.update({self.tree.insert("", 0, values=(e, formatear_tamano(t_res), formatear_duracion_columna(d), censurar_ruta(r), d)): r}))

                txt_estado = f"Analizando: {comp} / {len(pend)} (Analizados {analizados_base}) | Fallos nuevos {err} | Fallos viejos {fallos_viejos} | Ignorados {ignorados_tot}"
                self.safe_after(0, lambda c=comp, t=txt_estado: (self.progress.config(value=c), self.var_estado.set(t)))
        finally:
            ex.shutdown(wait=False, cancel_futures=True)
        msg_fin = "Escaneo pausado." if self.stop_event.is_set() else "Escaneo finalizado."
        self.root.after(0, lambda m=msg_fin: (self.btn_iniciar.config(state=tk.NORMAL, text="▶️ Iniciar / Reanudar", style="TButton"), self.btn_detener.config(state=tk.DISABLED, text="⏸️ Pausar / Detener", style="TButton"), self.var_estado.set(m)))

    def actualizar_estado_ui(self, txt): self.safe_after(0, lambda: self.var_estado.set(txt))
    def mostrar_menu_contextual(self, ev): return ui_tabla.mostrar_menu_contextual(self, ev)
    def copiar_problemas_seleccionados(self): return ui_tabla.copiar_problemas_seleccionados(self)
    def abrir_ubicacion(self): return ui_tabla.abrir_ubicacion(self)
    def abrir_video_seleccionado(self, ev): return ui_tabla.abrir_video_seleccionado(self, ev)
    def iniciar_recortar_video(self, rutas): return ui_tabla.iniciar_recortar_video(self, rutas)
    def iniciar_pegar_audio(self, ruta): return ui_tabla.iniciar_pegar_audio(self, ruta)
    def reanalizar_seleccionado(self): return ui_tabla.reanalizar_seleccionado(self)
    def reanalizar_postcreditos_seleccionado(self): return ui_tabla.reanalizar_postcreditos_seleccionado(self)
    def ignorar_directorio_seleccionado(self): return ui_tabla.ignorar_directorio_seleccionado(self)
    def ignorar_seleccionado(self): return ui_tabla.ignorar_seleccionado(self)
    def exportar_csv(self): return ui_tabla.exportar_csv(self)
    def seleccionar_todo_tree(self, event=None): return ui_tabla.seleccionar_todo_tree(self, event=None)
    def extender_seleccion_teclado(self, modo): return ui_tabla.extender_seleccion_teclado(self, modo)
    def comparar_pistas_seleccionado(self): return ui_tabla.comparar_pistas_seleccionado(self)

    def al_soltar_comparar(self, event): return ui_tabla.al_soltar_comparar(self, event)
    def seleccionar_dos_para_comparar(self): return ui_tabla.seleccionar_dos_para_comparar(self)
    def al_cerrar_ventana(self):
        self.stop_event.set()
        try:
            if hasattr(self, "tray") and self.tray:
                self.tray.detener()
        except Exception:
            pass
        try:
            self.db.cerrar()
        except Exception:
            pass
        try:
            self.root.destroy()
        except Exception:
            os._exit(0)
if __name__ == "__main__":
    root = TkinterDnD.Tk() if HAS_DND else tk.Tk()
    app = VideoAuditorApp(root)
    root.mainloop()
