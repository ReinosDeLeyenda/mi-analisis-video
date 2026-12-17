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
        main = ttk.Frame(self.root, padding="10")
        main.pack(fill=tk.BOTH, expand=True)
        top = ttk.Frame(main)
        top.pack(fill=tk.X, pady=(0, 8))

        f_rutas = ttk.LabelFrame(top, text="1. Discos o carpetas (Arrastra videos aqui)", padding="8")
        f_rutas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=(0, 8))
        self.listbox_rutas = tk.Listbox(f_rutas, height=4, width=32, selectmode=tk.EXTENDED)
        self.listbox_rutas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=(0, 6))
        if HAS_DND:
            for w in (f_rutas, self.listbox_rutas):
                w.drop_target_register(DND_FILES)
                w.dnd_bind("<<Drop>>", self.al_soltar_archivos)

        b_rutas = ttk.Frame(f_rutas)
        b_rutas.pack(side=tk.RIGHT, fill=tk.Y)
        ttk.Button(b_rutas, text="+ Carpeta/Disco", command=self.agregar_ruta).pack(fill=tk.X, pady=2)
        ttk.Button(b_rutas, text="+ Todos los Discos", command=self.agregar_todos_los_discos).pack(fill=tk.X, pady=2)
        ttk.Button(b_rutas, text="- Quitar", command=self.quitar_ruta).pack(fill=tk.X, pady=2)

        self.var_porcentaje = tk.StringVar(value="Fast")
        self.var_segundos = tk.StringVar(value="2")
        self.var_hwaccel = tk.StringVar(value="auto")
        self.var_hilos = tk.StringVar(value=str(min(8, os.cpu_count() or 4)))
        self.var_ignorar_micro = tk.BooleanVar(value=True)
        self.var_umbral_audio = tk.StringVar(value="0%")
        self.var_auto_update = tk.BooleanVar(value=True)
        self.var_muestras_vocales = tk.IntVar(value=5)
        self.var_modo_oscuro = tk.BooleanVar(value=False)

        f_ctrl = ttk.LabelFrame(top, text="2. Acciones", padding="8")
        f_ctrl.pack(side=tk.RIGHT, fill=tk.Y, padx=(8, 0))
        f_ctrl.columnconfigure(0, weight=1, uniform="act")
        f_ctrl.columnconfigure(1, weight=1, uniform="act")

        # Columna 1 (4 botones de escaneo/datos + Borrar Progreso abajo)
        self.btn_iniciar = ttk.Button(f_ctrl, text="▶️ Iniciar / Reanudar", command=self.iniciar_escaneo)
        self.btn_iniciar.grid(row=0, column=0, padx=3, pady=2, sticky="ew")
        self.btn_detener = ttk.Button(f_ctrl, text="⏸️ Pausar / Detener", command=self.detener_escaneo, state=tk.DISABLED)
        self.btn_detener.grid(row=1, column=0, padx=3, pady=2, sticky="ew")
        ttk.Button(f_ctrl, text="🔄 Reanalizar Selec.", command=self.reanalizar_seleccionado).grid(row=2, column=0, padx=3, pady=2, sticky="ew")
        ttk.Button(f_ctrl, text="📄 Exportar CSV", command=self.exportar_csv).grid(row=3, column=0, padx=3, pady=2, sticky="ew")
        self.btn_reiniciar = ttk.Button(f_ctrl, text="🗑️ Borrar Progreso", command=self.borrar_progreso)
        self.btn_reiniciar.grid(row=4, column=0, padx=3, pady=(4, 1), sticky="ew")
        ttk.Button(f_ctrl, text="📊 Estadísticas", command=lambda: abrir_ventana_estadisticas(self)).grid(row=4, column=1, padx=3, pady=(4, 1), sticky="ew")

        # Columna 2 (4 botones de configuración y ventana)
        ttk.Button(f_ctrl, text="⚙️ Configuración", command=lambda: abrir_ventana_configuracion(self)).grid(row=0, column=1, padx=3, pady=2, sticky="ew")
        ttk.Button(f_ctrl, text="🌐 Buscar Actualizaciones", command=lambda: buscar_actualizaciones(self, silencioso=False)).grid(row=1, column=1, padx=3, pady=2, sticky="ew")
        ttk.Button(f_ctrl, text="🗕 Minimizar al Tray", command=lambda: minimizar_a_tray(self)).grid(row=2, column=1, padx=3, pady=2, sticky="ew")
        self.btn_tema = ttk.Button(f_ctrl, text="🌙 Modo Oscuro", command=self.alternar_modo_oscuro)
        self.btn_tema.grid(row=3, column=1, padx=3, pady=2, sticky="ew")

        f_prog = ttk.Frame(main)
        f_prog.pack(fill=tk.X, pady=(0, 8))
        self.var_estado = tk.StringVar(value="Listo.")
        ttk.Label(f_prog, textvariable=self.var_estado, font=("Segoe UI", 9, "bold")).pack(anchor="w")
        self.progress = ttk.Progressbar(f_prog, mode="determinate")
        self.progress.pack(fill=tk.X, pady=(4, 0))

        f_tab = ttk.LabelFrame(main, text="Archivos con problemas (Doble clic: abrir | Clic derecho: opciones)", padding="5")
        f_tab.pack(fill=tk.BOTH, expand=True)
        self.tree = ttk.Treeview(f_tab, columns=("estado", "tamano", "duracion", "ruta", "detalle"), show="headings")
        for col, txt, w in (("estado", "Estado", 115), ("tamano", "Tamaño", 85), ("duracion", "Duración (V / A / %)", 165), ("ruta", "Ruta del Archivo", 370), ("detalle", "Detalle del Fallo", 340)):
            self.tree.heading(col, text=txt, command=lambda c=col: self.ordenar_columna(c, False))
            self.tree.column(col, width=w, anchor="center" if col in ("estado", "duracion") else ("e" if col == "tamano" else "w"))
        sy = ttk.Scrollbar(f_tab, orient=tk.VERTICAL, command=self.tree.yview)
        self.tree.configure(yscrollcommand=sy.set)
        self.tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        sy.pack(side=tk.RIGHT, fill=tk.Y)
        self.tree.bind("<Double-1>", self.abrir_video_seleccionado)
        self.tree.bind("<Button-3>", self.mostrar_menu_contextual)
        self.tree.bind("<Control-a>", self.seleccionar_todo_tree)
        self.tree.bind("<Control-A>", self.seleccionar_todo_tree)
        self.tree.bind("<Shift-Home>", lambda e: self.extender_seleccion_teclado("home"))
        self.tree.bind("<Shift-End>", lambda e: self.extender_seleccion_teclado("end"))
        self.tree.bind("<Shift-Prior>", lambda e: self.extender_seleccion_teclado("pgup"))
        self.tree.bind("<Shift-Next>", lambda e: self.extender_seleccion_teclado("pgdn"))
        self.tree.bind("<Shift-Up>", lambda e: self.extender_seleccion_teclado("up"))
        self.tree.bind("<Shift-Down>", lambda e: self.extender_seleccion_teclado("down"))

        self.menu = tk.Menu(self.root, tearoff=0)
        self.menu.add_command(label="Abrir ubicacion", command=self.abrir_ubicacion)
        self.menu.add_command(label="Reproducir video", command=lambda: self.abrir_video_seleccionado(None))
        self.menu.add_command(label="Copiar problema(s) al portapapeles", command=self.copiar_problemas_seleccionados)
        self.menu.add_separator()
        self.menu.add_command(label="Ver grafica de ondas", command=lambda: lanzar_ondas_hilo(self, [self._ruta_sel()]) if self._ruta_sel() else None)
        self.menu.add_command(label="Analisis profundo", command=lambda: abrir_ventana_diagnostico(self.root, self._ruta_sel()) if self._ruta_sel() else None)
        self.menu.add_command(label="Recortar video sobrante", command=lambda: lanzar_recorte_hilo(self, [self._ruta_fila(i) for i in self.tree.selection()]))
        self.menu.add_command(label="Pegar audio (rellenar pista incompleta)", command=lambda: self.iniciar_pegar_audio(self._ruta_sel()) if self._ruta_sel() else None)
        self.menu.add_command(label="🎙️ Comparar / Eliminar pistas duplicadas", command=self.comparar_pistas_seleccionado)
        self.menu.add_separator()
        self.menu.add_command(label="Reparar videos muy rotos (reconstruccion profunda)", command=lambda: lanzar_reparacion_profunda_hilo(self, [self._ruta_fila(i) for i in self.tree.selection()]))
        self.menu.add_command(label="Reanalizar seleccionado", command=self.reanalizar_seleccionado)
        self.menu.add_command(label="Ignorar archivo(s)", command=self.ignorar_seleccionado)
        self.menu.add_command(label="Ignorar directorio completo", command=self.ignorar_directorio_seleccionado)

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
        self.var_muestras_vocales.set(int(self.config.get("muestras_vocales", 5) or 5))
        self.var_modo_oscuro.set(bool(self.config.get("modo_oscuro", False)))
        aplicar_tema(self)
        recargar_tabla(self)

    def guardar_config_actual(self):
        self.config.update({"rutas": self.rutas, "porcentaje": self.var_porcentaje.get(), "segundos": int(self.var_segundos.get()), "hwaccel": self.var_hwaccel.get(), "hilos": int(self.var_hilos.get()), "ignorar_microerrores": bool(self.var_ignorar_micro.get()), "umbral_audio_pct": int(str(self.var_umbral_audio.get()).replace("%", "") or 0), "auto_update": bool(self.var_auto_update.get()), "muestras_vocales": int(self.var_muestras_vocales.get() or 5), "modo_oscuro": bool(self.var_modo_oscuro.get())})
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
        self.btn_iniciar.config(state=tk.DISABLED)
        self.btn_detener.config(state=tk.NORMAL)
        threading.Thread(target=self._hilo_escaneo, daemon=True).start()

    def detener_escaneo(self):
        self.stop_event.set()
        self.btn_detener.config(state=tk.DISABLED)

    def borrar_progreso(self):
        if messagebox.askyesno("Confirmar", "Borrar historial?"):
            self.db.borrar_todo()
            self.var_auto_update.set(bool(self.config.get("auto_update", True)))
        self.var_muestras_vocales.set(int(self.config.get("muestras_vocales", 5) or 5))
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
            self.safe_after(0, lambda: (self.btn_iniciar.config(state=tk.NORMAL), self.btn_detener.config(state=tk.DISABLED), self.var_estado.set(f"Al dia ({salt} saltados).")))
            return
        self.safe_after(0, lambda: self.progress.config(maximum=len(pend), value=0))
        pct, seg, hw, ign = (-1 if self.var_porcentaje.get() in ("Fast", "Turbo") else int(self.var_porcentaje.get())), int(self.var_segundos.get()), None if self.var_hwaccel.get() == "none" else self.var_hwaccel.get(), bool(self.var_ignorar_micro.get())
        umb_a = int(str(self.var_umbral_audio.get()).replace("%", "") or 0)
        c_ign_nc = [os.path.normcase(os.path.normpath(x)) for x in self.config.get("carpetas_ignoradas", list())]
        fallos_viejos = sum(1 for k, v in prev.items() if v[1] not in ("OK", "IGNORADO") and not any(os.path.normcase(os.path.normpath(k)).startswith(d + os.sep) for d in c_ign_nc) and not debe_ocultar_detalle(v[2], ign, umb_a))
        ignorados_tot = sum(1 for v in prev.values() if v[1] == "IGNORADO")
        analizados_base = len(prev)

        cola_profunda = queue.Queue()
        escaner_activo = [True]

        def _hilo_profundizador_10pct():
            while escaner_activo[0] and not self.stop_event.is_set():
                try:
                    ruta_err, tam_err = cola_profunda.get(timeout=0.5)
                except queue.Empty:
                    continue
                if self.stop_event.is_set():
                    break
                try:
                    res_p = analizar_video_individual(ruta_err, tam_err, 10, seg, hw, ign, self.stop_event)
                    if res_p and res_p[2] != "OK":
                        r_p, t_p, est_p, det_p = res_p
                        self.db.guardar_resultado(r_p, t_p, est_p, det_p)
                        def _upd_fila(rv=r_p, tv=t_p, ev=est_p, dv=det_p):
                            for iid, ruta_guardada in list(self.rutas_reales_tree.items()):
                                if ruta_guardada == rv and self.tree.exists(iid):
                                    self.tree.item(
                                        iid,
                                        values=(formatear_estado_visual(ev, dv), formatear_tamano(tv), formatear_duracion_columna(dv), censurar_ruta(rv), dv),
                                        tags=(clasificar_severidad(ev, dv),)
                                    )
                                    break
                        self.safe_after(0, _upd_fila)
                except Exception:
                    pass
                finally:
                    escaner_activo[0] = False
                    cola_profunda.task_done()

        if pct == -1:
            threading.Thread(target=_hilo_profundizador_10pct, daemon=True).start()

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
            escaner_activo[0] = False
            ex.shutdown(wait=False, cancel_futures=True)
        msg_fin = "Escaneo pausado." if self.stop_event.is_set() else "Escaneo finalizado."
        self.root.after(0, lambda m=msg_fin: (self.btn_iniciar.config(state=tk.NORMAL), self.btn_detener.config(state=tk.DISABLED), self.var_estado.set(m)))

    def actualizar_estado_ui(self, txt): self.safe_after(0, lambda: self.var_estado.set(txt))
    def mostrar_menu_contextual(self, ev):
        f = self.tree.identify_row(ev.y)
        if f:
            if f not in self.tree.selection(): self.tree.selection_set(f)
            self.menu.tk_popup(ev.x_root, ev.y_root)

    def copiar_problemas_seleccionados(self):
        sel = self.tree.selection()
        if not sel: return
        lineas = []
        for iid in sel:
            vals = self.tree.item(iid, 'values')
            lineas.append(' | '.join(str(v) for v in vals))
        self.root.clipboard_clear()
        self.root.clipboard_append('\n'.join(lineas))
        self.var_estado.set(f'Copiado(s) {len(lineas)} problema(s) al portapapeles.')

    def abrir_ubicacion(self):
        r = self._ruta_sel()
        if r and os.path.exists(r): subprocess.Popen(["explorer", "/select,", r])

    def abrir_video_seleccionado(self, ev):
        r = self._ruta_sel()
        if r and os.path.exists(r): os.startfile(r)

    def iniciar_recortar_video(self, rutas):
        if rutas: lanzar_recorte_hilo(self, rutas)

    def iniciar_pegar_audio(self, ruta):
        if ruta and os.path.exists(ruta): lanzar_pegar_audio_hilo(self, ruta)

    def reanalizar_seleccionado(self):
        sel = self.tree.selection()
        if sel: lanzar_reanalisis_hilo(self, [(i, self._ruta_fila(i)) for i in sel])

    def ignorar_directorio_seleccionado(self):
        sel = self.tree.selection()
        if not sel: return
        dirs_nuevos = set()
        for iid in sel:
            r = self._ruta_fila(iid)
            d = os.path.normpath(os.path.dirname(r))
            if d and os.path.exists(d):
                dirs_nuevos.add(d)
        if not dirs_nuevos: return
        lista_str = "\n".join(censurar_ruta(d) for d in sorted(dirs_nuevos))
        if not messagebox.askyesno("Ignorar directorio(s)", f"¿Ocultar todos los archivos actuales y omitir en futuros escaneos estos directorios?\n\n{lista_str}"):
            return
        actuales = list(self.config.get("carpetas_ignoradas", list()))
        for d in dirs_nuevos:
            if d not in actuales:
                actuales.append(d)
        self.config["carpetas_ignoradas"] = actuales
        self.guardar_config_actual()
        self.var_auto_update.set(bool(self.config.get("auto_update", True)))
        self.var_muestras_vocales.set(int(self.config.get("muestras_vocales", 5) or 5))
        self.var_modo_oscuro.set(bool(self.config.get("modo_oscuro", False)))
        aplicar_tema(self)
        recargar_tabla(self)
        self.var_estado.set(f"Directorio(s) ignorados: {len(dirs_nuevos)}")

    def ignorar_seleccionado(self):
        for iid in list(self.tree.selection()):
            r = self._ruta_fila(iid)
            self.db.guardar_resultado(r, os.path.getsize(r) if os.path.exists(r) else -1, "IGNORADO", "Ignorado manualmente")
            self.tree.delete(iid)

    def exportar_csv(self):
        umb_a = int(str(self.var_umbral_audio.get()).replace("%", "") or 0)
        filas = [(v[1], formatear_tamano(v[0]), formatear_duracion_columna(v[2]), censurar_ruta(k), v[2]) for k, v in self.db.obtener_analizados().items() if v[1] not in ("OK", "IGNORADO") and not debe_ocultar_detalle(v[2], self.var_ignorar_micro.get(), umb_a)]
        if not filas: return
        d = filedialog.asksaveasfilename(defaultextension=".csv", filetypes=[("CSV", "*.csv")], initialfile="reporte.csv")
        if d:
            with open(d, "w", newline="", encoding="utf-8-sig") as f:
                w = csv.writer(f, delimiter=";")
                w.writerow(["Estado", "Tamaño", "Duración (V / A / %)", "Ruta", "Detalle"])
                w.writerows(filas)

    def seleccionar_todo_tree(self, event=None):
        hijos = self.tree.get_children("")
        if hijos:
            self.tree.selection_set(hijos)
        return "break"

    def extender_seleccion_teclado(self, modo):
        hijos = list(self.tree.get_children(""))
        if not hijos:
            return "break"
        actual = self.tree.focus() or (self.tree.selection()[0] if self.tree.selection() else hijos[0])
        try:
            idx_ini = hijos.index(actual)
        except ValueError:
            idx_ini = 0

        if modo == "home":
            idx_fin = 0
        elif modo == "end":
            idx_fin = len(hijos) - 1
        elif modo == "pgup":
            salto = max(1, int(self.tree.winfo_height() // 22) - 1)
            idx_fin = max(0, idx_ini - salto)
        elif modo == "up":
            idx_fin = max(0, idx_ini - 1)
        elif modo == "down":
            idx_fin = min(len(hijos) - 1, idx_ini + 1)
        elif modo == "pgdn":
            salto = max(1, int(self.tree.winfo_height() // 22) - 1)
            idx_fin = min(len(hijos) - 1, idx_ini + salto)
        else:
            return "break"

        lo, hi = min(idx_ini, idx_fin), max(idx_ini, idx_fin)
        self.tree.selection_add(hijos[lo:hi + 1])
        destino = hijos[idx_fin]
        self.tree.focus(destino)
        self.tree.see(destino)
        return "break"

    def comparar_pistas_seleccionado(self):
        sel = self.tree.selection()
        if not sel: return
        ruta = self.rutas_reales_tree.get(sel[0])
        if ruta and os.path.exists(ruta):
            lanzar_comparar_eliminar_pistas_hilo(self, ruta)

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
