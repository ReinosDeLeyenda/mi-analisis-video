import os
import json
import sqlite3
import subprocess
import threading
import concurrent.futures
import csv
import tempfile
import tkinter as tk
try:
    from tkinterdnd2 import DND_FILES, TkinterDnD
    HAS_DND = True
except ImportError:
    HAS_DND = False
from tkinter import ttk, filedialog, messagebox
from pathlib import Path

CONFIG_FILE = "config_auditor.json"
DB_FILE = "progreso_auditor.db"
EXTENSIONES = {".mp4", ".mkv", ".avi", ".mov", ".wmv", ".flv", ".webm", ".m4v", ".ts"}

FALSOS_POSITIVOS = (
    "Missing reference picture",
    "File ended prematurely",
    "Overread SPS by",
    "reference picture missing during reorder",
    "reference picture missing during reorder",
    "no keyframe",
    "Header missing",
    "non monotonically",
    "Last message repeated",
    "co located POCs unavailable",
    "low_delay flag set incorrectly",
    "deprecated pixel format used",
    "ac-tex damaged",
    "Error submitting packet to decoder",
    "Invalid data found when processing input",
    "skipping samples due to side data",
    "Could not find ref with POC",
    "mmco: unref short failure",
    "Input buffer exhausted before END element found",
    "is out-of-range",
    "Error constructing the frame RPS",
    "number of reference frames"
)

MICRO_ERRORES_AUDIO = (
    "big_values too big",
    "invalid block type",
    "invalid frame size",
    "invalid bitstream id",
    "error decoding the audio block",
    "new coupling coordinates must be present",
    "Error while decoding MPEG audio frame",
    "unable to determine channel mode",
    "new bit allocation info must be present",
    "invalid coupling range",
    "Decode error rate",
    "invalid coupling range",
    "Decode error rate"
)

class VideoAuditorApp:
    def __init__(self, root):
        self.root = root
        self.root.title("Auditor de Vídeos Corruptos (GPU + Multihilo)")
        self.root.geometry("980x680")
        self.root.minsize(800, 580)

        self.rutas = []
        self.cola_prioritaria = []
        self.ondas_imagenes = []
        self.rutas_reales_tree = {}
        self.escaneando = False
        self.stop_event = threading.Event()
        self.db_lock = threading.Lock()

        self.init_db()
        self.config = self.cargar_config()

        self.crear_widgets()
        self.restaurar_estado_ui()

        self.root.protocol("WM_DELETE_WINDOW", self.al_cerrar)

    def censurar_ruta(self, ruta):
        import re
        # Censura desde la unidad/raíz hasta el nombre de usuario (Windows: C:\Users\nombre\... | Linux/Mac: /home/nombre/... o /Users/nombre/...)
        ruta_cens = re.sub(r'^[A-Za-z]:\\Users\\[^\\]+', '~', ruta, flags=re.IGNORECASE)
        ruta_cens = re.sub(r'^/(?:Users|home)/[^/]+', '~', ruta_cens)
        return ruta_cens

    def detectar_saltos_tiempo(self, ruta_video, umbral_seg=20.0):
        """Revisa timestamps de keyframes ordenados para detectar cortes/huecos reales sin falsos positivos de B-frames."""
        saltos = []
        cmd = [
            "ffprobe", "-v", "error",
            "-select_streams", "v:0",
            "-skip_frame", "nokey",
            "-show_entries", "packet=pts_time",
            "-of", "csv=p=0",
            ruta_video
        ]
        try:
            res = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30, creationflags=self._subprocess_flags())
            if res.returncode != 0:
                return saltos
            tiempos = []
            for linea in res.stdout.splitlines():
                val = linea.strip().rstrip(",")
                if not val or val == "N/A":
                    continue
                try:
                    tiempos.append(float(val))
                except ValueError:
                    continue
            tiempos.sort()
            for i in range(1, len(tiempos)):
                diff = tiempos[i] - tiempos[i - 1]
                if diff > umbral_seg:
                    saltos.append((tiempos[i - 1], tiempos[i], diff))
        except Exception:
            pass
        return saltos

    def detectar_saltos_audio(self, ruta_video, umbral_seg=15.0):
        """Revisa timestamps de paquetes de audio para detectar huecos o saltos internos del muxer."""
        saltos = []
        cmd = [
            "ffprobe", "-v", "error",
            "-select_streams", "a:0",
            "-show_entries", "packet=pts_time",
            "-of", "csv=p=0",
            ruta_video
        ]
        try:
            res = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30, creationflags=self._subprocess_flags())
            if res.returncode != 0:
                return saltos
            prev_t = None
            for linea in res.stdout.splitlines()[::25]:  # Muestrea cada 25 paquetes (~0.8s) para máxima velocidad
                val = linea.strip().rstrip(",")
                if not val or val == "N/A":
                    continue
                try:
                    t = float(val)
                except ValueError:
                    continue
                if prev_t is not None:
                    diff = t - prev_t
                    if diff > umbral_seg or diff < -2.0:
                        saltos.append((prev_t, t, diff))
                prev_t = t
        except Exception:
            pass
        return saltos

    def mostrar_overlay(self, titulo, subtitulo="Por favor espera..."):
        def _show():
            if hasattr(self, "overlay_frame") and self.overlay_frame.winfo_exists():
                self.lbl_ov_titulo.config(text=titulo)
                self.lbl_ov_sub.config(text=subtitulo)
                return
            self.overlay_frame = tk.Frame(self.root, bg="#2b2b2b", bd=2, relief=tk.RAISED, padx=24, pady=18)
            self.overlay_frame.place(relx=0.5, rely=0.5, anchor="center")

            self.lbl_ov_titulo = tk.Label(self.overlay_frame, text=titulo, bg="#2b2b2b", fg="#ffffff", font=("Segoe UI", 10, "bold"))
            self.lbl_ov_titulo.pack(pady=(0, 4))

            self.lbl_ov_sub = tk.Label(self.overlay_frame, text=subtitulo, bg="#2b2b2b", fg="#cccccc", font=("Segoe UI", 9))
            self.lbl_ov_sub.pack(pady=(0, 10))

            self.pb_overlay = ttk.Progressbar(self.overlay_frame, mode="indeterminate", length=340)
            self.pb_overlay.pack()
            self.pb_overlay.start(12)
            self.overlay_frame.lift()
        self.root.after(0, _show)

    def actualizar_overlay(self, subtitulo):
        def _upd():
            if hasattr(self, "overlay_frame") and self.overlay_frame.winfo_exists():
                self.lbl_ov_sub.config(text=subtitulo)
        self.root.after(0, _upd)

    def ocultar_overlay(self):
        def _hide():
            if hasattr(self, "overlay_frame") and self.overlay_frame.winfo_exists():
                self.pb_overlay.stop()
                self.overlay_frame.destroy()
        self.root.after(0, _hide)

    def init_db(self):
        with sqlite3.connect(DB_FILE) as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS archivos_analizados (
                    ruta TEXT PRIMARY KEY,
                    tamano INTEGER,
                    estado TEXT,
                    detalle TEXT,
                    fecha DATETIME DEFAULT CURRENT_TIMESTAMP
                )
            """)
            conn.commit()

    def cargar_config(self):
        default = {
            "rutas": [],
            "paso_porcentaje": 10,
            "segundos_muestra": 2,
            "hwaccel": "auto",
            "hilos": 4, "ignorar_microerrores": True
        }
        if os.path.exists(CONFIG_FILE):
            try:
                with open(CONFIG_FILE, "r", encoding="utf-8") as f:
                    default.update(json.load(f))
            except Exception:
                pass
        return default

    def guardar_config(self):
        self.config["rutas"] = self.rutas
        self.config["paso_porcentaje"] = int(self.var_porcentaje.get())
        self.config["segundos_muestra"] = int(self.var_segundos.get())
        self.config["hwaccel"] = self.var_hwaccel.get()
        self.config["hilos"] = int(self.var_hilos.get()); self.config["ignorar_microerrores"] = bool(self.var_ignorar_micro.get())
        with open(CONFIG_FILE, "w", encoding="utf-8") as f:
            json.dump(self.config, f, indent=4, ensure_ascii=False)

    def obtener_analizados_db(self):
        with self.db_lock, sqlite3.connect(DB_FILE) as conn:
            cursor = conn.execute("SELECT ruta, tamano, estado, detalle FROM archivos_analizados")
            return {row[0]: (row[1], row[2], row[3]) for row in cursor.fetchall()}

    def guardar_resultado_db(self, ruta, tamano, estado, detalle):
        with self.db_lock, sqlite3.connect(DB_FILE) as conn:
            conn.execute("""
                INSERT OR REPLACE INTO archivos_analizados (ruta, tamano, estado, detalle)
                VALUES (?, ?, ?, ?)
            """, (ruta, tamano, estado, detalle))
            conn.commit()

    def crear_widgets(self):
        style = ttk.Style()
        style.theme_use("clam")

        main_frame = ttk.Frame(self.root, padding="10")
        main_frame.pack(fill=tk.BOTH, expand=True)

        top_container = ttk.Frame(main_frame)
        top_container.pack(fill=tk.X, pady=(0, 8))

        # Columna Izquierda: Discos / Carpetas
        frame_rutas = ttk.LabelFrame(top_container, text="1. Discos o carpetas (Arrastra vídeos aquí)", padding="8")
        if HAS_DND:
            frame_rutas.drop_target_register(DND_FILES)
            frame_rutas.dnd_bind("<<Drop>>", self.al_soltar_archivos)
        frame_rutas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=(0, 8))

        self.listbox_rutas = tk.Listbox(frame_rutas, height=4, width=32, selectmode=tk.EXTENDED)
        self.listbox_rutas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=(0, 6))
        if HAS_DND:
            self.listbox_rutas.drop_target_register(DND_FILES)
            self.listbox_rutas.dnd_bind("<<Drop>>", self.al_soltar_archivos)

        btn_rutas_frame = ttk.Frame(frame_rutas)
        btn_rutas_frame.pack(side=tk.RIGHT, fill=tk.Y)

        ttk.Button(btn_rutas_frame, text="+ Carpeta/Disco", command=self.agregar_ruta).pack(fill=tk.X, pady=2)
        ttk.Button(btn_rutas_frame, text="+ Todos los Discos", command=self.agregar_todos_los_discos).pack(fill=tk.X, pady=2)
        ttk.Button(btn_rutas_frame, text="- Quitar", command=self.quitar_ruta).pack(fill=tk.X, pady=2)

        # Columna Central: Los 5 botones de control en vertical entre discos y configuración
        frame_ctrl = ttk.LabelFrame(top_container, text="Acciones", padding="6")
        frame_ctrl.pack(side=tk.LEFT, fill=tk.Y, padx=(0, 8))

        self.btn_iniciar = ttk.Button(frame_ctrl, text="▶ Iniciar / Reanudar", command=self.iniciar_escaneo)
        self.btn_iniciar.pack(fill=tk.X, pady=1)

        self.btn_detener = ttk.Button(frame_ctrl, text="⏸ Pausar / Detener", command=self.detener_escaneo, state=tk.DISABLED)
        self.btn_detener.pack(fill=tk.X, pady=1)

        self.btn_reanalizar = ttk.Button(frame_ctrl, text="🔄 Reanalizar Selec.", command=self.reanalizar_seleccionado)
        self.btn_reanalizar.pack(fill=tk.X, pady=1)

        self.btn_reiniciar = ttk.Button(frame_ctrl, text="🗑 Borrar Progreso", command=self.borrar_progreso)
        self.btn_reiniciar.pack(fill=tk.X, pady=1)

        self.btn_exportar = ttk.Button(frame_ctrl, text="💾 Exportar CSV", command=self.exportar_csv)
        self.btn_exportar.pack(fill=tk.X, pady=1)

        # Columna Derecha: Configuración compacta aprovechando el espacio libre
        frame_params = ttk.LabelFrame(top_container, text="2. Configuración de análisis y aceleración", padding="8")
        frame_params.pack(side=tk.RIGHT, fill=tk.BOTH)

        ttk.Label(frame_params, text="Muestreo (%):").grid(row=0, column=0, padx=4, pady=2, sticky="w")
        self.var_porcentaje = tk.StringVar()
        combo_pct = ttk.Combobox(frame_params, textvariable=self.var_porcentaje, width=7, state="readonly",
                                 values=["0", "5", "10", "20", "25", "50", "100"])
        combo_pct.grid(row=0, column=1, padx=4, pady=2, sticky="w")

        ttk.Label(frame_params, text="Segs/muestra:").grid(row=0, column=2, padx=(10, 4), pady=2, sticky="w")
        self.var_segundos = tk.StringVar()
        ttk.Spinbox(frame_params, from_=1, to=30, textvariable=self.var_segundos, width=5).grid(row=0, column=3, padx=4, pady=2, sticky="w")

        ttk.Label(frame_params, text="Aceleración GPU:").grid(row=1, column=0, padx=4, pady=4, sticky="w")
        self.var_hwaccel = tk.StringVar()
        combo_hw = ttk.Combobox(frame_params, textvariable=self.var_hwaccel, width=10, state="readonly",
                                values=["auto", "cuda", "d3d11va", "vaapi", "videotoolbox", "none"])
        combo_hw.grid(row=1, column=1, padx=4, pady=4, sticky="w")

        ttk.Label(frame_params, text="Hilos simultáneos:").grid(row=1, column=2, padx=(10, 4), pady=4, sticky="w")
        self.var_hilos = tk.StringVar()
        ttk.Spinbox(frame_params, from_=1, to=16, textvariable=self.var_hilos, width=5).grid(row=1, column=3, padx=4, pady=4, sticky="w")

        ttk.Label(frame_params, text="Muestreo: 0%=Cabecera/audio | 10%=Cada 10% | 100%=Completo", foreground="#555555", font=("Segoe UI", 8)).grid(row=2, column=0, columnspan=4, padx=4, pady=(2, 4), sticky="w")

        self.var_ignorar_micro = tk.BooleanVar(value=True)
        ttk.Checkbutton(
            frame_params,
            text="Ignorar micro-errores imperceptibles de audio (1 paquete)",
            variable=self.var_ignorar_micro,
            command=self.al_cambiar_filtro_micro
        ).grid(row=3, column=0, columnspan=4, padx=4, pady=(2, 0), sticky="w")

        self.var_estado = tk.StringVar(value="Listo para escanear.")
        ttk.Label(main_frame, textvariable=self.var_estado, font=("Segoe UI", 9, "bold")).pack(anchor="w")

        self.progress = ttk.Progressbar(main_frame, mode="determinate")
        self.progress.pack(fill=tk.X, pady=(4, 8))

        frame_tabla = ttk.LabelFrame(main_frame, text="Archivos con problemas reales (Doble clic para abrir vídeo)", padding="5")
        frame_tabla.pack(fill=tk.BOTH, expand=True)

        columnas = ("estado", "ruta", "detalle")
        self.tree = ttk.Treeview(frame_tabla, columns=columnas, show="headings")
        self.tree.heading("estado", text="Estado")
        self.tree.heading("ruta", text="Ruta del Archivo")
        self.tree.heading("detalle", text="Detalle del Fallo")

        self.tree.column("estado", width=130, anchor="center")
        self.tree.column("ruta", width=430, anchor="w")
        self.tree.column("detalle", width=360, anchor="w")

        self.tree.bind("<Double-1>", self.abrir_video_seleccionado)
        self.tree.bind("<Button-3>", self.mostrar_menu_contextual)

        self.menu_tabla = tk.Menu(self.root, tearoff=0)
        self.menu_tabla.add_command(label="📂 Abrir ubicación", command=self.abrir_ubicacion_seleccionada)
        self.menu_tabla.add_command(label="▶ Reproducir vídeo", command=lambda: self.abrir_video_seleccionado(None))
        self.menu_tabla.add_separator()
        self.menu_tabla.add_command(label="📊 Ver gráfica de ondas", command=self.ver_ondas_seleccionado)
        self.menu_tabla.add_command(label="🔍 Análisis profundo (diagnóstico completo)", command=self.analisis_profundo_seleccionado)
        self.menu_tabla.add_command(label="🩹 Pegar audio (rellenar pista incompleta)", command=self.pegar_audio_seleccionado)
        self.menu_tabla.add_command(label="✂️ Recortar vídeo sobrante (ajustar al audio)", command=self.recortar_video_seleccionado)
        self.menu_tabla.add_separator()
        self.menu_tabla.add_command(label="🔄 Reanalizar seleccionado", command=self.reanalizar_seleccionado)
        self.menu_tabla.add_command(label="🙈 Ignorar archivo(s)", command=self.marcar_como_ok_seleccionado)
        self.menu_tabla.add_command(label="🔧 Reparar índice (Remux MKV)", command=self.reparar_seleccionado)

        scroll_y = ttk.Scrollbar(frame_tabla, orient=tk.VERTICAL, command=self.tree.yview)
        self.tree.configure(yscrollcommand=scroll_y.set)

        self.tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        scroll_y.pack(side=tk.RIGHT, fill=tk.Y)

    def mostrar_menu_contextual(self, event):
        fila = self.tree.identify_row(event.y)
        if fila:
            self.tree.selection_set(fila)
            self.menu_tabla.tk_popup(event.x_root, event.y_root)

    def abrir_ubicacion_seleccionada(self):
        item = self.tree.selection()
        if not item:
            return
        ruta = os.path.normpath(self.rutas_reales_tree.get(item[0], self.tree.item(item[0], "values")[1]))
        if os.path.exists(ruta):
            if os.name == "nt":
                subprocess.Popen(["explorer", "/select,", ruta])
            else:
                subprocess.Popen(["xdg-open", os.path.dirname(ruta)])
        elif os.path.exists(os.path.dirname(ruta)):
            os.startfile(os.path.dirname(ruta))
        else:
            messagebox.showwarning("No encontrado", "Ni el archivo ni su carpeta existen ya en esa ruta.")

    def reparar_seleccionado(self):
        item = self.tree.selection()
        if not item:
            return
        ruta = os.path.normpath(self.rutas_reales_tree.get(item[0], self.tree.item(item[0], "values")[1]))
        if os.path.exists(ruta):
            self.reparar_archivo_remux(ruta)

    def reparar_archivo_remux(self, ruta_origen):
        p = Path(ruta_origen)
        ruta_salida = str(p.with_name(f"{p.stem}_REPARADO.mkv"))
        self.var_estado.set(f"🔧 Reparando índice MKV de: {p.name}...")

        def _worker():
            cmd = ["ffmpeg", "-y", "-v", "error", "-i", ruta_origen, "-map", "0", "-c", "copy", ruta_salida]
            try:
                res = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300, creationflags=self._subprocess_flags())
                if res.returncode == 0 and os.path.exists(ruta_salida):
                    self.root.after(0, lambda: self.var_estado.set(f"✅ Índice reparado: {os.path.basename(ruta_salida)}"))
                    self.root.after(0, lambda: messagebox.showinfo("Reparación completada", f"Se ha creado el archivo con índice reconstruido:\n\n{self.censurar_ruta(ruta_salida)}"))
                    if os.name == "nt":
                        subprocess.Popen(["explorer", "/select,", ruta_salida])
                else:
                    err = res.stderr.strip()[:250] if res.stderr else "Error desconocido"
                    self.root.after(0, lambda: messagebox.showerror("Error al reparar", f"No se pudo reconstruir el contenedor:\n{err}"))
            except Exception as e:
                self.root.after(0, lambda: messagebox.showerror("Error", str(e)))

        threading.Thread(target=_worker, daemon=True).start()

    def marcar_como_ok_seleccionado(self):
        seleccion = list(self.tree.selection())
        if not seleccion:
            return
        marcados = 0
        for iid in seleccion:
            ruta = os.path.normpath(self.rutas_reales_tree.get(iid, self.tree.item(iid, "values")[1]))
            try:
                tam = os.path.getsize(ruta) if os.path.exists(ruta) else -1
            except OSError:
                tam = -1
            self.guardar_resultado_db(ruta, tam, "IGNORADO", "Ignorado manualmente por el usuario")
            self.rutas_reales_tree.pop(iid, None)
            self.tree.delete(iid)
            marcados += 1
        self.var_estado.set(f"✅ {marcados} archivo(s) marcados como OK e ignorados para futuros escaneos.")

    def reanalizar_seleccionado(self):
        seleccion = self.tree.selection()
        if not seleccion:
            messagebox.showinfo("Sin selección", "Selecciona uno o varios archivos de la tabla para reanalizarlos.")
            return

        items_a_revisar = []
        for iid in seleccion:
            ruta = os.path.normpath(self.rutas_reales_tree.get(iid, self.tree.item(iid, "values")[1]))
            items_a_revisar.append((iid, ruta))

        self.mostrar_overlay("🔄 Reanalizando archivos seleccionados", f"Procesando {len(items_a_revisar)} archivo(s)...")
        threading.Thread(target=self._hilo_reanalizar, args=(items_a_revisar,), daemon=True).start()

    def _hilo_reanalizar(self, items_a_revisar):
        paso_pct = int(self.var_porcentaje.get())
        seg_muestra = int(self.var_segundos.get())
        hwaccel = None if self.var_hwaccel.get() == "none" else self.var_hwaccel.get()

        reparados = 0
        for iid, ruta in items_a_revisar:
            if not os.path.exists(ruta):
                with self.db_lock, sqlite3.connect(DB_FILE) as conn:
                    conn.execute("DELETE FROM archivos_analizados WHERE ruta = ?", (ruta,))
                    conn.commit()
                self.root.after(0, lambda i=iid: self.tree.delete(i))
                reparados += 1
                continue

            try:
                tam = os.path.getsize(ruta)
            except OSError:
                tam = -1

            _, tam, estado, detalle = self.analizar_video_individual(ruta, tam, paso_pct, seg_muestra, hwaccel)
            self.guardar_resultado_db(ruta, tam, estado, detalle)

            if estado == "OK":
                reparados += 1
                self.root.after(0, lambda i=iid: self.tree.delete(i))
            else:
                self.root.after(0, lambda i=iid, e=estado, r=self.censurar_ruta(ruta), d=detalle: self.tree.item(i, values=(e, r, d)))

        self.ocultar_overlay(); self.actualizar_estado_ui(f"🔄 Reanálisis completado: {reparados}/{len(items_a_revisar)} reparados o eliminados de la lista.")

    def _obtener_duracion_stream(self, stream):
        if "duration" in stream:
            try:
                return float(stream["duration"])
            except Exception:
                pass
        tag_d = stream.get("tags", {}).get("DURATION", "")
        if ":" in tag_d:
            try:
                p = tag_d.split(":")
                return int(p[0]) * 3600 + int(p[1]) * 60 + float(p[2])
            except Exception:
                pass
        return 0.0

    def recortar_video_seleccionado(self):
        seleccion = self.tree.selection()
        if not seleccion:
            messagebox.showinfo("Sin selección", "Selecciona primero un vídeo de la tabla para recortarlo.")
            return
        rutas = []
        for iid in seleccion:
            r = os.path.normpath(self.rutas_reales_tree.get(iid, self.tree.item(iid, "values")[1]))
            if os.path.exists(r):
                rutas.append(r)
        if not rutas:
            messagebox.showwarning("Archivo no encontrado", "El archivo seleccionado no existe en el disco.")
            return
        self.iniciar_recortar_video(rutas)

    def iniciar_recortar_video(self, rutas):
        self.mostrar_overlay("✂️ Recortando vídeo sobrante", f"Analizando {len(rutas)} archivo(s)...")
        threading.Thread(target=self._hilo_recortar_video, args=(rutas,), daemon=True).start()

    def _hilo_recortar_video(self, rutas):
        recortados = 0
        try:
            for ruta_video in rutas:
                nombre = os.path.basename(ruta_video)
                res = subprocess.run(
                    ["ffprobe", "-v", "error", "-show_entries", "format=duration:stream=codec_type,duration:stream_tags=DURATION", "-of", "json", ruta_video],
                    capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=20, creationflags=self._subprocess_flags()
                )
                datos = json.loads(res.stdout or "{}")
                dur_vid = float(datos.get("format", {}).get("duration", 0))
                audios = [s for s in datos.get("streams", []) if s.get("codec_type") == "audio"]
                durs_a = [self._obtener_duracion_stream(a) for a in audios if self._obtener_duracion_stream(a) > 0]

                if not durs_a or dur_vid <= 0:
                    if len(rutas) == 1:
                        self.root.after(0, lambda: messagebox.showwarning("No se puede recortar", "Razón: No se pudo leer la duración exacta del vídeo o de sus pistas de audio."))
                    continue

                fin_audio = max(durs_a)
                min_audio = min(durs_a)

                if (dur_vid - fin_audio) <= 5:
                    if (dur_vid - min_audio) > 5 and len(rutas) == 1:
                        respuesta = [False]
                        evento_resp = threading.Event()
                        m_corta, s_corta = divmod(int(min_audio), 60)
                        m_vid, s_vid = divmod(int(dur_vid), 60)
                        def _preguntar():
                            respuesta[0] = messagebox.askyesno(
                                "Pista secundaria completa detectada",
                                f"Razón: Una pista de audio dura lo mismo que el vídeo ({m_vid}:{s_vid:02d}), mientras que la otra acaba en {m_corta}:{s_corta:02d}.\n\n"
                                f"Si el tramo final es metraje sobrante de otra serie, ¿quieres recortar el vídeo y todas las pistas igualmente a {m_corta}:{s_corta:02d}?"
                            )
                            evento_resp.set()
                        self.root.after(0, _preguntar)
                        evento_resp.wait()
                        if respuesta[0]:
                            fin_audio = min_audio
                        else:
                            continue
                    else:
                        if len(rutas) == 1:
                            self.root.after(0, lambda: messagebox.showinfo(
                                "No se puede recortar",
                                "Razón: Todas las pistas de audio duran prácticamente lo mismo que el vídeo (no hay metraje mudo sobrante al final)."
                            ))
                        continue

                carpeta = os.path.dirname(ruta_video)
                temp_out = os.path.join(carpeta, f"TEMP_REC_{nombre}")

                self.actualizar_overlay(f"Recortando {nombre} a {int(fin_audio//60)}:{int(fin_audio%60):02d}...")
                cmd = [
                    "ffmpeg", "-y", "-v", "error",
                    "-i", ruta_video,
                    "-t", str(fin_audio),
                    "-map", "0",
                    "-c", "copy",
                    temp_out
                ]
                res_ff = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=180, creationflags=self._subprocess_flags())
                if res_ff.returncode == 0 and os.path.exists(temp_out) and os.path.getsize(temp_out) > 1024:
                    os.remove(ruta_video)
                    os.rename(temp_out, ruta_video)
                    recortados += 1
                else:
                    err_ff = (res_ff.stderr or "Error desconocido").strip()[:250]
                    if os.path.exists(temp_out):
                        os.remove(temp_out)
                    if len(rutas) == 1:
                        self.root.after(0, lambda e=err_ff: messagebox.showerror("Error al recortar", f"FFmpeg no pudo recortar el archivo:\n{e}"))
        except Exception as ex:
            self.root.after(0, lambda e=str(ex): messagebox.showerror("Error inesperado", e))
        finally:
            self.ocultar_overlay()

        self.actualizar_estado_ui(f"✅ Recorte finalizado: {recortados}/{len(rutas)} archivo(s) ajustados.")
        if recortados > 0:
            self.root.after(0, lambda: messagebox.showinfo("Vídeo Recortado", f"Se recortó el vídeo sobrante en {recortados} archivo(s) sin pérdida de calidad.\n\nPulsa '🔄 Reanalizar Selec.' para limpiarlos de la lista."))

    def pegar_audio_seleccionado(self):
        item = self.tree.selection()
        if not item:
            return
        ruta = os.path.normpath(self.rutas_reales_tree.get(item[0], self.tree.item(item[0], "values")[1]))
        if os.path.exists(ruta):
            self.iniciar_pegar_audio(ruta)

    def iniciar_pegar_audio(self, ruta_video):
        self.mostrar_overlay("🩹 Pegando pista de audio", f"Analizando pistas en {os.path.basename(ruta_video)}...")
        threading.Thread(target=self._hilo_pegar_audio, args=(ruta_video,), daemon=True).start()

    def _hilo_pegar_audio(self, ruta_video):
        try:
            res = subprocess.run(
                ["ffprobe", "-v", "error", "-show_entries", "format=duration:stream=index,codec_type,codec_name,sample_rate,channels,duration:stream_tags=DURATION,language,title", "-of", "json", ruta_video],
                capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=20, creationflags=self._subprocess_flags()
            )
            datos = json.loads(res.stdout or "{}")
            dur_total = float(datos.get("format", {}).get("duration", 0))
            audios = [s for s in datos.get("streams", []) if s.get("codec_type") == "audio"]

            if len(audios) < 2:
                self.root.after(0, lambda: messagebox.showwarning("No compatible", "Este vídeo necesita al menos 2 pistas de audio para rellenar el tramo faltante."))
                self.ocultar_overlay(); self.actualizar_estado_ui("Listo.")
                return

            dur_a1 = self._obtener_duracion_stream(audios[0])
            dur_a2 = self._obtener_duracion_stream(audios[1])

            if 0 < dur_a1 < (max(dur_total, dur_a2) - 3):
                pista_corta, pista_fuente, dur_corta = 0, 1, dur_a1
            elif 0 < dur_a2 < (max(dur_total, dur_a1) - 3):
                pista_corta, pista_fuente, dur_corta = 1, 0, dur_a2
            else:
                self.root.after(0, lambda: messagebox.showinfo("Audio completo", "Ambas pistas de audio cubren ya prácticamente todo el episodio."))
                self.ocultar_overlay(); self.actualizar_estado_ui("Listo.")
                return

            punto_corte = max(0.0, dur_corta - 1.0)
            sr = audios[pista_corta].get("sample_rate", "48000")
            canales = str(audios[pista_corta].get("channels", 2))
            layout = "stereo" if canales == "2" else "5.1"

            base, _ = os.path.splitext(ruta_video)
            salida = f"{base}_audio_reparado.mkv"

            self.actualizar_overlay(f"Uniendo Pista {pista_corta + 1} + Pista {pista_fuente + 1} desde {int(punto_corte//60)}:{int(punto_corte%60):02d}...")

            filtro = (
                f"[0:a:{pista_corta}]atrim=0:{punto_corte},asetpts=PTS-STARTPTS,aresample={sr}:async=1,aformat=channel_layouts={layout}[a1];"
                f"[0:a:{pista_fuente}]atrim=start={punto_corte},asetpts=PTS-STARTPTS,aresample={sr}:async=1,aformat=channel_layouts={layout}[a2];"
                f"[a1][a2]concat=n=2:v=0:a=1[aout]"
            )

            tags_corta = audios[pista_corta].get("tags", {})
            lang_corta = tags_corta.get("language", "")
            title_corta = tags_corta.get("title", "")

            meta_args = []
            if lang_corta:
                meta_args.extend([f"-metadata:s:a:{pista_corta}", f"language={lang_corta}"])
            if title_corta:
                meta_args.extend([f"-metadata:s:a:{pista_corta}", f"title={title_corta}"])

            if pista_corta == 0:
                map_args = ["-map", "0:v:0", "-map", "[aout]", "-map", "0:a:1", "-map", "0:s?", "-c:v", "copy", "-c:a:0", "ac3", "-b:a:0", "384k", "-c:a:1", "copy", "-c:s", "copy", "-disposition:a:0", "default"] + meta_args
            else:
                map_args = ["-map", "0:v:0", "-map", "0:a:0", "-map", "[aout]", "-map", "0:s?", "-c:v", "copy", "-c:a:0", "copy", "-c:a:1", "ac3", "-b:a:1", "384k", "-c:s", "copy", "-disposition:a:0", "default"] + meta_args

            cmd = ["ffmpeg", "-y", "-v", "error", "-i", ruta_video, "-filter_complex", filtro] + map_args + [salida]

            res_ff = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300, creationflags=self._subprocess_flags())
            if res_ff.returncode == 0 and os.path.exists(salida):
                self.ocultar_overlay(); self.actualizar_estado_ui(f"✅ Audio pegado correctamente: {os.path.basename(salida)}")
                self.root.after(0, lambda s=salida: messagebox.showinfo("Audio Reparado", f"Se ha creado el archivo con el audio completo:\n\n{self.censurar_ruta(s)}"))
            else:
                err = res_ff.stderr.strip()[:300]
                self.ocultar_overlay(); self.actualizar_estado_ui("❌ Error al pegar audio.")
                self.root.after(0, lambda e=err: messagebox.showerror("Error FFmpeg", f"No se pudo unir el audio:\n{e}"))
        except Exception as ex:
            self.ocultar_overlay(); self.actualizar_estado_ui("❌ Error inesperado al pegar audio.")
            self.root.after(0, lambda e=str(ex): messagebox.showerror("Error", e))

    def analisis_profundo_seleccionado(self):
        item = self.tree.selection()
        if not item:
            return
        ruta = os.path.normpath(self.rutas_reales_tree.get(item[0], self.tree.item(item[0], "values")[1]))
        if not os.path.exists(ruta):
            messagebox.showwarning("No encontrado", "El archivo no existe en esa ruta.")
            return

        win = tk.Toplevel(self.root)
        win.title(f"🔍 Análisis Profundo - {os.path.basename(ruta)}")
        win.geometry("820x520")

        top_f = ttk.Frame(win, padding="8")
        top_f.pack(fill=tk.X)
        ttk.Label(top_f, text=f"Archivo: {self.censurar_ruta(ruta)}", font=("Segoe UI", 9, "bold")).pack(side=tk.LEFT)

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
        ttk.Button(btn_f, text="📋 Copiar informe", command=lambda: (self.root.clipboard_clear(), self.root.clipboard_append(txt.get("1.0", tk.END)))).pack(side=tk.RIGHT)

        def _worker():
            import re
            # 1. Información detallada de pistas con ffprobe
            cmd_p = ["ffprobe", "-v", "error", "-show_entries", "format=format_name,duration,bit_rate:stream=index,codec_type,codec_name,width,height,r_frame_rate,channels,sample_rate:stream_tags=language,title,DURATION", "-of", "json", ruta]
            res_p = subprocess.run(cmd_p, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30, creationflags=self._subprocess_flags())
            info_json = json.loads(res_p.stdout or "{}")

            # 2. Escaneo completo 100% con marcas de tiempo cada segundo
            cmd_f = ["ffmpeg", "-v", "warning", "-stats", "-stats_period", "0.5", "-i", ruta, "-f", "null", "-"]
            res_f = subprocess.run(cmd_f, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=600, creationflags=self._subprocess_flags())

            ultimo_t = 0.0
            eventos = []
            for linea in (res_f.stderr or "").splitlines():
                m_t = re.search(r"time=(\d+):(\d+):(\d+\.\d+)", linea)
                if m_t:
                    ultimo_t = int(m_t.group(1))*3600 + int(m_t.group(2))*60 + float(m_t.group(3))
                elif linea.strip() and not linea.startswith("frame=") and not linea.startswith("size="):
                    m_min, m_seg = divmod(int(ultimo_t), 60)
                    eventos.append((ultimo_t, f"[{m_min:02d}:{m_seg:02d}] {linea.strip()}"))

            # Construir informe legible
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
                if len(eventos) <= 5 and span <= 2.0:
                    lineas_out.append("💡 DIAGNÓSTICO: Fallo puntual aislado (< 2 segundos). Suele ser un micro-artefacto imperceptible o de cabecera que no afecta al visionado.")
                else:
                    lineas_out.append("💡 DIAGNÓSTICO: Errores recurrentes o prolongados a lo largo del archivo. Revisa los minutos indicados abajo.")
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

            self.root.after(0, _mostrar)

        threading.Thread(target=_worker, daemon=True).start()

    def ver_ondas_seleccionado(self):
        item = self.tree.selection()
        if not item:
            return
        ruta = os.path.normpath(self.rutas_reales_tree.get(item[0], self.tree.item(item[0], "values")[1]))
        if os.path.exists(ruta):
            self.mostrar_grafica_ondas([ruta])

    def abrir_video_seleccionado(self, event):
        item = self.tree.selection()
        if not item:
            return
        ruta = self.rutas_reales_tree.get(item[0], self.tree.item(item[0], "values")[1])
        if os.path.exists(ruta):
            os.startfile(ruta)

    def _insertar_fila_tabla(self, estado, ruta, detalle):
        iid = self.tree.insert("", 0, values=(estado, self.censurar_ruta(ruta), detalle))
        self.rutas_reales_tree[iid] = ruta

    def restaurar_estado_ui(self):
        self.rutas = self.config.get("rutas", [])
        for r in self.rutas:
            self.listbox_rutas.insert(tk.END, r)

        self.var_porcentaje.set(str(self.config.get("paso_porcentaje", 10)))
        self.var_segundos.set(str(self.config.get("segundos_muestra", 2)))
        self.var_hwaccel.set(self.config.get("hwaccel", "auto"))
        self.var_hilos.set(str(self.config.get("hilos", 4)))
        self.var_ignorar_micro.set(bool(self.config.get("ignorar_microerrores", True)))

        analizados = self.obtener_analizados_db()
        errores_previos = 0
        for ruta, (_, estado, detalle) in analizados.items():
            if estado not in ("OK", "IGNORADO") and not (self.var_ignorar_micro.get() and any(m in detalle for m in MICRO_ERRORES_AUDIO)):
                iid = self.tree.insert("", tk.END, values=(estado, self.censurar_ruta(ruta), detalle)); self.rutas_reales_tree[iid] = ruta
                errores_previos += 1

        if analizados:
            self.var_estado.set(f"Sesión restaurada: {len(analizados)} archivos verificados ({errores_previos} con errores).")
    def agregar_todos_los_discos(self):
        detectados = []
        # 1. Unidades con letra (locales, USB y unidades de red mapeadas)
        if os.name == "nt":
            import string
            for letra in string.ascii_uppercase:
                unidad = f"{letra}:\\"
                if letra != "C" and os.path.exists(unidad):
                    detectados.append(unidad)
            # 2. Rutas UNC conectadas (\\servidor\recurso)
            try:
                res = subprocess.run(["net", "use"], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=5, creationflags=self._subprocess_flags())
                for linea in res.stdout.splitlines():
                    for parte in linea.split():
                        if parte.startswith("\\\\") and os.path.exists(parte):
                            detectados.append(os.path.normpath(parte))
            except Exception:
                pass
        else:
            detectados.append("/")

        anadidos = 0
        for ruta in detectados:
            if ruta not in self.rutas:
                self.rutas.append(ruta)
                self.listbox_rutas.insert(tk.END, ruta)
                anadidos += 1

        if anadidos > 0:
            self.guardar_config()
            self.var_estado.set(f"Se añadieron {anadidos} unidades/discos nuevos.")
        else:
            messagebox.showinfo("Sin cambios", "Todos los discos y rutas de red detectados ya estaban en la lista.")

    def al_soltar_archivos(self, event):
        elementos = self.root.tk.splitlist(event.data)
        videos_soltados = []
        for elem in elementos:
            ruta = os.path.normpath(elem)
            if os.path.isfile(ruta) and Path(ruta).suffix.lower() in EXTENSIONES:
                if ruta not in self.cola_prioritaria:
                    self.cola_prioritaria.append(ruta)
                videos_soltados.append(ruta)
            elif os.path.isdir(ruta):
                if ruta not in self.rutas:
                    self.rutas.append(ruta)
                    self.listbox_rutas.insert(tk.END, ruta)
                for r_dir, _, files in os.walk(ruta):
                    for fl in files:
                        if Path(fl).suffix.lower() in EXTENSIONES:
                            fp = os.path.normpath(os.path.join(r_dir, fl))
                            if fp not in self.cola_prioritaria:
                                self.cola_prioritaria.append(fp)
                            videos_soltados.append(fp)

        self.guardar_config()
        if videos_soltados:
            self.var_estado.set(f"⚡ Analizando {len(videos_soltados)} vídeo(s) arrastrados y generando ondas...")
            threading.Thread(target=self._procesar_drop_inmediato, args=(videos_soltados,), daemon=True).start()

    def _procesar_drop_inmediato(self, videos):
        paso_pct = int(self.var_porcentaje.get())
        seg_muestra = int(self.var_segundos.get())
        hwaccel = None if self.var_hwaccel.get() == "none" else self.var_hwaccel.get()
        for vid in videos:
            try:
                tam = os.path.getsize(vid)
            except OSError:
                tam = -1
            ruta, tam, estado, detalle = self.analizar_video_individual(vid, tam, paso_pct, seg_muestra, hwaccel)
            self.guardar_resultado_db(ruta, tam, estado, detalle)
            if estado not in ("OK", "IGNORADO") and not (self.var_ignorar_micro.get() and any(m in detalle for m in MICRO_ERRORES_AUDIO)):
                self.root.after(0, lambda e=estado, r=ruta, d=detalle: self._insertar_fila_tabla(e, r, d))
        self.root.after(0, lambda v=videos: self.mostrar_grafica_ondas(v))

    def mostrar_grafica_ondas(self, videos):
        if not videos:
            return
        win = tk.Toplevel(self.root)
        win.title("Gráfica de Ondas por Pista de Audio (Vídeos Arrastrados)")
        win.geometry("880x620")

        notebook = ttk.Notebook(win)
        notebook.pack(fill=tk.BOTH, expand=True, padx=8, pady=8)

        temp_dir = tempfile.gettempdir()
        for idx, vid in enumerate(videos):
            tab = ttk.Frame(notebook, padding="8")
            nombre = os.path.basename(vid)
            notebook.add(tab, text=nombre[:28])

            header_tab = ttk.Frame(tab)
            header_tab.pack(fill=tk.X, pady=(0, 6))
            ttk.Label(header_tab, text=f"Archivo: {self.censurar_ruta(vid)}", font=("Segoe UI", 9, "bold")).pack(side=tk.LEFT)
            ttk.Button(header_tab, text="🔧 Reparar Índice (Remux)", command=lambda v=vid: self.reparar_archivo_remux(v)).pack(side=tk.RIGHT)

            # Obtener duración y lista de pistas de audio individuales
            duracion_seg = 0.0
            pistas_audio = []
            try:
                res_info = subprocess.run(
                    ["ffprobe", "-v", "error", "-show_entries", "format=duration:stream=index,codec_name,duration:stream_tags=language,DURATION", "-select_streams", "a", "-of", "json", vid],
                    capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=15, creationflags=self._subprocess_flags()
                )
                data_info = json.loads(res_info.stdout or "{}")
                duracion_seg = float(data_info.get("format", {}).get("duration", 0))
                pistas_audio = data_info.get("streams", [])
            except Exception:
                pass

            if not pistas_audio:
                ttk.Label(tab, text="⚠️ Este archivo no contiene pistas de audio.", foreground="red").pack(expand=True)
                continue

            durs_validas = [self._obtener_duracion_stream(p) for p in pistas_audio if self._obtener_duracion_stream(p) > 0]
            if durs_validas and duracion_seg > 0 and max(durs_validas) < (duracion_seg - 10):
                fin_real = max(durs_validas)
                ttk.Button(
                    header_tab,
                    text=f"✂️ Recortar vídeo sobrante en {int(fin_real//60)}:{int(fin_real%60):02d}",
                    command=lambda v=vid: self.iniciar_recortar_video([v])
                ).pack(side=tk.RIGHT, padx=4)

            if len(pistas_audio) >= 2:
                dur_p1 = self._obtener_duracion_stream(pistas_audio[0])
                dur_p2 = self._obtener_duracion_stream(pistas_audio[1])
                if 0 < dur_p1 < (max(duracion_seg, dur_p2) - 3):
                    ttk.Button(
                        header_tab,
                        text=f"🩹 Rellenar Pista 1 desde {int(dur_p1//60)}:{int(dur_p1%60):02d} con Pista 2",
                        command=lambda v=vid: self.iniciar_pegar_audio(v)
                    ).pack(side=tk.RIGHT, padx=4)
                elif 0 < dur_p2 < (max(duracion_seg, dur_p1) - 3):
                    ttk.Button(
                        header_tab,
                        text=f"🩹 Rellenar Pista 2 desde {int(dur_p2//60)}:{int(dur_p2%60):02d} con Pista 1",
                        command=lambda v=vid: self.iniciar_pegar_audio(v)
                    ).pack(side=tk.RIGHT, padx=4)

            alto_pista = max(130, min(260, int(440 / len(pistas_audio))))
            ancho_w = 820

            for a_idx, stream in enumerate(pistas_audio):
                idioma = stream.get("tags", {}).get("language", "desconocido").upper()
                codec = stream.get("codec_name", "audio")
                ttk.Label(tab, text=f"Pista Audio #{a_idx + 1} [{idioma} - {codec}]:", font=("Segoe UI", 8, "bold")).pack(anchor="w", pady=(4, 0))

                img_path = os.path.join(temp_dir, f"onda_{idx}_a{a_idx}_{os.getpid()}.png")
                cmd_wave = [
                    "ffmpeg", "-y", "-v", "quiet",
                    "-i", vid,
                    "-filter_complex", f"[0:a:{a_idx}]aformat=channel_layouts=mono,showwavespic=s={ancho_w}x{alto_pista}:colors=#1f77b4:scale=sqrt",
                    "-frames:v", "1", img_path
                ]
                res = subprocess.run(cmd_wave, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=45, creationflags=self._subprocess_flags())
                if res.returncode == 0 and os.path.exists(img_path):
                    foto = tk.PhotoImage(file=img_path)
                    self.ondas_imagenes.append(foto)

                    canvas = tk.Canvas(tab, width=ancho_w + 20, height=alto_pista + 38, bg="#f0f0f0", highlightthickness=0)
                    canvas.pack(pady=(0, 4))
                                        # Si la pista de audio es más corta que el vídeo, recortar/ajustar el ancho visual al punto donde acaba el audio
                    dur_pista = 0.0
                    tag_d = stream.get("tags", {}).get("DURATION", "")
                    if ":" in tag_d:
                        try:
                            p_t = tag_d.split(":")
                            dur_pista = int(p_t[0])*3600 + int(p_t[1])*60 + float(p_t[2])
                        except Exception:
                            pass
                    if duracion_seg > 0 and 0 < dur_pista < (duracion_seg - 120):
                        ancho_real = max(20, int(ancho_w * (dur_pista / duracion_seg)))
                        img_recortada = os.path.join(temp_dir, f"onda_rec_{idx}_a{a_idx}_{os.getpid()}.png")
                        subprocess.run(
                            ["ffmpeg", "-y", "-v", "quiet", "-i", vid, "-filter_complex", f"[0:a:{a_idx}]aformat=channel_layouts=mono,showwavespic=s={ancho_real}x{alto_pista}:colors=#d9534f:scale=sqrt", "-frames:v", "1", img_recortada],
                            capture_output=True, timeout=45, creationflags=self._subprocess_flags()
                        )
                        if os.path.exists(img_recortada):
                            foto = tk.PhotoImage(file=img_recortada)
                            self.ondas_imagenes.append(foto)
                    canvas.create_image(10, 4, anchor="nw", image=foto)
                    if duracion_seg > 0 and 0 < dur_pista < (duracion_seg - 120):
                        x_corte = 10 + max(20, int(ancho_w * (dur_pista / duracion_seg)))
                        canvas.create_line(x_corte, 4, x_corte, alto_pista + 8, fill="red", width=2)
                        canvas.create_text(x_corte + 4, 14, text=f"FIN AUDIO ({int(dur_pista//60)}:{int(dur_pista%60):02d})", anchor="nw", fill="red", font=("Segoe UI", 8, "bold"))

                    y_eje = alto_pista + 8
                    canvas.create_line(10, y_eje, 10 + ancho_w, y_eje, fill="#333333", width=1.5)

                    if duracion_seg > 0:
                        # Detectar marcas de tiempo exactas con errores en esta pista
                        cmd_err = ["ffmpeg", "-v", "error", "-stats", "-stats_period", "1", "-i", vid, "-map", f"0:a:{a_idx}", "-f", "null", "-"]
                        res_err = subprocess.run(cmd_err, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60, creationflags=self._subprocess_flags())
                        ultimo_t = 0.0
                        tiempos_fallo = []
                        import re
                        for linea in res_err.stderr.splitlines():
                            m_time = re.search(r"time=(\d+):(\d+):(\d+\.\d+)", linea)
                            if m_time:
                                ultimo_t = int(m_time.group(1))*3600 + int(m_time.group(2))*60 + float(m_time.group(3))
                            elif linea.strip() and not any(fp in linea for fp in FALSOS_POSITIVOS):
                                tiempos_fallo.append(ultimo_t)

                        if a_idx == 0:
                            saltos_vid = self.detectar_saltos_tiempo(vid, umbral_seg=20.0)
                            saltos_filtrados = []
                            ultimo_x = -999
                            for t_ini, t_fin, diff in saltos_vid:
                                x_s = 10 + (t_ini / duracion_seg) * ancho_w
                                if abs(x_s - ultimo_x) >= 18:
                                    saltos_filtrados.append((t_ini, t_fin, x_s))
                                    ultimo_x = x_s
                            for idx_s, (t_ini, t_fin, x_s) in enumerate(saltos_filtrados[:6]):
                                canvas.create_line(x_s, 4, x_s, y_eje, fill="#ff8c00", width=2, dash=(4, 2))
                                m1, s1 = divmod(int(t_ini), 60)
                                m2, s2 = divmod(int(t_fin), 60)
                                y_txt = 28 + (idx_s % 3) * 14
                                canvas.create_text(x_s + 4, y_txt, text=f"SALTO {m1}:{s1:02d}->{m2}:{s2:02d}", anchor="nw", fill="#d96b00", font=("Segoe UI", 8, "bold"))
                            if len(saltos_filtrados) > 6:
                                canvas.create_text(16, 4, text=f"⚠️ +{len(saltos_filtrados)-6} saltos de índice adicionales", anchor="nw", fill="#d96b00", font=("Segoe UI", 8, "bold"))

                        for t_err in set(int(t) for t in tiempos_fallo):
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
                    ttk.Label(tab, text=f"❌ Pista Audio #{a_idx + 1} [{idioma}] corrupta o ilegible.", foreground="red").pack(anchor="w")

    def al_cambiar_filtro_micro(self):
        self.guardar_config()
        for item in self.tree.get_children():
            self.tree.delete(item)
        self.rutas_reales_tree.clear()
        analizados = self.obtener_analizados_db()
        ignorar = self.var_ignorar_micro.get()
        for ruta, (_, estado, detalle) in analizados.items():
            if estado not in ("OK", "IGNORADO"):
                if ignorar and any(m in detalle for m in MICRO_ERRORES_AUDIO):
                    continue
                iid = self.tree.insert("", tk.END, values=(estado, self.censurar_ruta(ruta), detalle))
                self.rutas_reales_tree[iid] = ruta

    def agregar_ruta(self):
        carpeta = filedialog.askdirectory(title="Selecciona disco duro o carpeta con vídeos")
        if carpeta:
            carpeta = os.path.normpath(carpeta)
            if carpeta not in self.rutas:
                self.rutas.append(carpeta)
                self.listbox_rutas.insert(tk.END, carpeta)
                self.guardar_config()

    def quitar_ruta(self):
        seleccion = list(self.listbox_rutas.curselection())
        for idx in reversed(seleccion):
            ruta = self.listbox_rutas.get(idx)
            self.rutas.remove(ruta)
            self.listbox_rutas.delete(idx)
        self.guardar_config()

    def borrar_progreso(self):
        if self.escaneando:
            return
        if messagebox.askyesno("Confirmar", "¿Borrar historial guardado y empezar desde cero?"):
            with self.db_lock, sqlite3.connect(DB_FILE) as conn:
                conn.execute("DELETE FROM archivos_analizados")
                conn.commit()
            for item in self.tree.get_children():
                self.tree.delete(item)
            self.progress["value"] = 0
            self.var_estado.set("Historial borrado. Listo para empezar desde cero.")

    def exportar_csv(self):
        archivo = filedialog.asksaveasfilename(
            defaultextension=".csv",
            filetypes=[("Archivo CSV", "*.csv")],
            initialfile="reporte_videos_corruptos.csv"
        )
        if not archivo:
            return

        with sqlite3.connect(DB_FILE) as conn:
            cursor = conn.execute("SELECT estado, ruta, detalle, fecha FROM archivos_analizados WHERE estado != 'OK'")
            filas = cursor.fetchall()

        with open(archivo, "w", newline="", encoding="utf-8-sig") as f:
            writer = csv.writer(f, delimiter=";")
            writer.writerow(["Estado", "Ruta del Archivo", "Detalle del Error", "Fecha Análisis"])
            writer.writerows([(e, self.censurar_ruta(r), d, f_an) for e, r, d, f_an in filas])

        messagebox.showinfo("Exportado", f"Se exportaron {len(filas)} registros con errores.")

    def iniciar_escaneo(self, solo_prioritarios=False):
        if not self.rutas and not self.cola_prioritaria:
            messagebox.showwarning("Sin rutas", "Añade al menos un disco duro o carpeta antes de iniciar.")
            return

        self.guardar_config()
        self.escaneando = True
        self.stop_event.clear()

        self.btn_iniciar.config(state=tk.DISABLED)
        self.btn_reiniciar.config(state=tk.DISABLED)
        self.btn_detener.config(state=tk.NORMAL)

        threading.Thread(target=self.proceso_escaneo_background, args=(solo_prioritarios,), daemon=True).start()

    def detener_escaneo(self):
        self.stop_event.set()
        self.btn_detener.config(state=tk.DISABLED)
        self.var_estado.set("Deteniendo hilos de forma segura...")

    def proceso_escaneo_background(self, solo_prioritarios=False):
        if self.cola_prioritaria:
            prioritarios = list(self.cola_prioritaria)
            self.cola_prioritaria.clear()
            self.actualizar_estado_ui(f"⚡ Analizando {len(prioritarios)} vídeo(s) arrastrados con prioridad...")
            paso_pct = int(self.var_porcentaje.get())
            seg_muestra = int(self.var_segundos.get())
            hwaccel = None if self.var_hwaccel.get() == "none" else self.var_hwaccel.get()
            for vid in prioritarios:
                try:
                    tam = os.path.getsize(vid)
                except OSError:
                    tam = -1
                ruta, tam, estado, detalle = self.analizar_video_individual(vid, tam, paso_pct, seg_muestra, hwaccel)
                self.guardar_resultado_db(ruta, tam, estado, detalle)
                if estado not in ("OK", "IGNORADO") and not (self.var_ignorar_micro.get() and any(m in detalle for m in MICRO_ERRORES_AUDIO)):
                    self.root.after(0, lambda e=estado, r=ruta, d=detalle: self._insertar_fila_tabla(e, r, d))
            self.root.after(0, lambda v=prioritarios: self.mostrar_grafica_ondas(v))
            if solo_prioritarios and not self.rutas:
                self.finalizar_escaneo_ui(f"Análisis prioritario y gráfica de ondas listos ({len(prioritarios)} archivo(s)).")
                return
        self.actualizar_estado_ui("Buscando archivos de vídeo (ignorando carpetas del sistema)...")

        todos_los_videos = []
        for ruta_base in self.rutas:
            if self.stop_event.is_set():
                break
            if not os.path.exists(ruta_base):
                continue
            for root_dir, dirs, files in os.walk(ruta_base):
                dirs[:] = [d for d in dirs if not d.startswith("$") and d not in ("System Volume Information", "Windows", "Program Files", "Program Files (x86)", "ProgramData", "AppData")]
                if self.stop_event.is_set():
                    break
                for file in files:
                    if Path(file).suffix.lower() in EXTENSIONES:
                        full_path = os.path.normpath(os.path.join(root_dir, file))
                        todos_los_videos.append(full_path)

        if self.stop_event.is_set():
            self.finalizar_escaneo_ui("Escaneo cancelado durante la búsqueda.")
            return

        analizados_previos = self.obtener_analizados_db()
        pendientes = []
        saltados = 0

        for v in todos_los_videos:
            try:
                tamano_actual = os.path.getsize(v)
                if v in analizados_previos and analizados_previos[v][0] == tamano_actual:
                    saltados += 1
                else:
                    pendientes.append((v, tamano_actual))
            except OSError:
                pendientes.append((v, -1))

        total_pendientes = len(pendientes)
        if total_pendientes == 0:
            self.finalizar_escaneo_ui(f"¡Todo al día! Los {saltados} vídeos encontrados ya estaban analizados.")
            return

        self.root.after(0, lambda: self.progress.configure(maximum=total_pendientes, value=0))

        paso_pct = int(self.var_porcentaje.get())
        seg_muestra = int(self.var_segundos.get())
        hwaccel = self.var_hwaccel.get()
        if hwaccel == "none":
            hwaccel = None
        max_hilos = int(self.var_hilos.get())

        procesados = 0
        errores_nuevos = 0

        with concurrent.futures.ThreadPoolExecutor(max_workers=max_hilos) as executor:
            futuros = {
                executor.submit(self.analizar_video_individual, ruta, tam, paso_pct, seg_muestra, hwaccel): ruta
                for ruta, tam in pendientes
            }

            for futuro in concurrent.futures.as_completed(futuros):
                if self.stop_event.is_set():
                    executor.shutdown(wait=False, cancel_futures=True)
                    break

                ruta, tam, estado, detalle = futuro.result()
                self.guardar_resultado_db(ruta, tam, estado, detalle)

                procesados += 1
                if estado not in ("OK", "IGNORADO") and not (self.var_ignorar_micro.get() and any(m in detalle for m in MICRO_ERRORES_AUDIO)):
                    errores_nuevos += 1
                    self.root.after(0, lambda e=estado, r=ruta, d=detalle: self._insertar_fila_tabla(e, r, d))

                msg = f"Analizando: {procesados}/{total_pendientes} (Saltados: {saltados}) | Fallos reales: {errores_nuevos}"
                self.root.after(0, lambda p=procesados, m=msg: self.actualizar_barra(p, m))

        if self.stop_event.is_set():
            self.finalizar_escaneo_ui(f"Pausado en {procesados}/{total_pendientes}. Progreso guardado.")
        else:
            self.finalizar_escaneo_ui(f"Completado. {procesados} vídeos nuevos revisados ({errores_nuevos} errores reales).")
    def analizar_video_individual(self, ruta_video, tamano, paso_pct, seg_muestra, hwaccel):
        if self.stop_event.is_set():
            return ruta_video, tamano, "CANCELADO", ""

        cmd_probe = [
            "ffprobe", "-v", "error",
            "-show_entries", "format=duration:stream=codec_type,duration:stream_tags=DURATION,language,title",
            "-of", "json", ruta_video
        ]
        try:
            res = subprocess.run(cmd_probe, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30, creationflags=self._subprocess_flags())
            if res.returncode != 0:
                return ruta_video, tamano, "CORRUPTO_CABECERA", res.stderr.strip()[:200]

            datos = json.loads(res.stdout or "{}")
            streams = datos.get("streams", [])
            tiene_video = any(s.get("codec_type") == "video" for s in streams)
            tiene_audio = any(s.get("codec_type") == "audio" for s in streams)
            duracion = float(datos.get("format", {}).get("duration", 0))
        except subprocess.TimeoutExpired:
            return ruta_video, tamano, "TIMEOUT_CABECERA", "Bloqueo al leer metadatos"
        except Exception as e:
            return ruta_video, tamano, "ERROR_LECTURA", str(e)[:200]

        problemas = []
        if not tiene_video:
            problemas.append("Sin pista de vídeo")
                # Comprobar desfase real entre pistas de audio y vídeo (distinguiendo vídeo truncado al final)
        if duracion > 15 and tiene_audio and Path(ruta_video).suffix.lower() != ".avi":
            audios_info = []
            for idx_s, s in enumerate(streams):
                if s.get("codec_type") == "audio":
                    dur_a = 0.0
                    if "duration" in s:
                        try:
                            dur_a = float(s["duration"])
                        except Exception:
                            pass
                    if dur_a <= 0:
                        tag_dur = s.get("tags", {}).get("DURATION", "")
                        if ":" in tag_dur:
                            try:
                                partes = tag_dur.split(":")
                                dur_a = int(partes[0])*3600 + int(partes[1])*60 + float(partes[2])
                            except Exception:
                                pass
                    lang = s.get("tags", {}).get("language", f"#{idx_s}").upper()
                    audios_info.append((lang, dur_a))

            durs_validas = [d for _, d in audios_info if d > 0]
            if durs_validas:
                max_audio = max(durs_validas)
                # Si TODAS las pistas de audio terminan mucho antes que el vídeo, comprobar si el vídeo está truncado/corrupto al final
                if (duracion - max_audio) > 120:
                    cmd_fin = ["ffmpeg", "-v", "error", "-ss", str(max_audio + 5), "-i", ruta_video, "-t", "2", "-f", "null", "-"]
                    res_fin = subprocess.run(cmd_fin, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=20, creationflags=self._subprocess_flags())
                    if res_fin.returncode != 0 or (res_fin.stderr or "").strip() or "frame=    0" in (res_fin.stderr or ""):
                        problemas.append(f"Vídeo truncado/corrupto al final (corte en {int(max_audio//60)}:{int(max_audio%60):02d} vs cabecera {int(duracion//60)}:{int(duracion%60):02d})")
                    else:
                        for lang, dur_a in audios_info:
                            if dur_a > 0 and (duracion - dur_a) > 120:
                                problemas.append(f"Audio [{lang}] incompleto ({int(dur_a//60)}:{int(dur_a%60):02d} vs vídeo {int(duracion//60)}:{int(duracion%60):02d})")
                else:
                    # Al menos una pista llega al final; reportar si otra pista concreta es más corta
                    for lang, dur_a in audios_info:
                        if dur_a > 0 and (duracion - dur_a) > 120:
                            problemas.append(f"Audio [{lang}] incompleto ({int(dur_a//60)}:{int(dur_a%60):02d} vs vídeo {int(duracion//60)}:{int(duracion%60):02d})")

        if not tiene_audio:
            problemas.append("Sin pista de audio")
        if duracion <= 0:
            problemas.append("Duración inválida (0s)")
            return ruta_video, tamano, "ERROR_DURACION", " | ".join(problemas)

        if paso_pct > 0 and tiene_video:
            puntos = [0] if paso_pct >= 100 else list(range(0, 100, paso_pct))
            if paso_pct < 100 and 98 not in puntos:
                puntos.append(98)

            duracion_a_leer = duracion if paso_pct >= 100 else seg_muestra

            for pct in puntos:
                if self.stop_event.is_set():
                    break
                seg_inicio = (duracion * pct) / 100.0
                if seg_inicio + duracion_a_leer > duracion:
                    seg_inicio = max(0, duracion - duracion_a_leer)

                cmd_ff = ["ffmpeg", "-v", "error"]
                if hwaccel:
                    cmd_ff.extend(["-hwaccel", hwaccel])
                cmd_ff.extend([
                    "-ss", str(seg_inicio),
                    "-i", ruta_video,
                    "-t", str(duracion_a_leer),
                    "-f", "null", "-"
                ])

                try:
                    res_ff = subprocess.run(cmd_ff, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60, creationflags=self._subprocess_flags())
                    if hwaccel and any(x in res_ff.stderr.lower() for x in ("cuda", "hwaccel", "nvdec", "hardware accelerator")):
                        cmd_cpu = [x for x in cmd_ff if x not in ("-hwaccel", hwaccel)]
                        res_ff = subprocess.run(cmd_cpu, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60, creationflags=self._subprocess_flags())
                    ignorados = FALSOS_POSITIVOS + (MICRO_ERRORES_AUDIO if self.var_ignorar_micro.get() else ())
                    lineas_reales = [
                        l for l in res_ff.stderr.splitlines()
                        if l.strip() and not any(fp in l for fp in ignorados)
                    ]
                    if res_ff.returncode != 0 or lineas_reales:
                        err_linea = lineas_reales[0] if lineas_reales else "Fallo crítico de decodificación"
                        problemas.append(f"[{pct}% min {int(seg_inicio//60)}] {err_linea[:300]}")
                        break
                except subprocess.TimeoutExpired:
                    problemas.append(f"[{pct}%] Timeout/Congelación en min {int(seg_inicio//60)}")
                    break

        if paso_pct > 0 and tiene_video and Path(ruta_video).suffix.lower() != ".avi" and not self.stop_event.is_set():
            saltos = self.detectar_saltos_tiempo(ruta_video, umbral_seg=20.0)
            for t_ini, t_fin, diff in saltos[:3]:
                m1, s1 = divmod(int(t_ini), 60)
                m2, s2 = divmod(int(t_fin), 60)
                problemas.append(f"Salto temporal ({m1}:{s1:02d} -> {m2}:{s2:02d}, -{int(diff)}s)")
            if len(saltos) > 3:
                problemas.append(f"(+{len(saltos)-3} saltos más)")

            if tiene_audio:
                saltos_a = self.detectar_saltos_audio(ruta_video, umbral_seg=15.0)
                for t_ini, t_fin, diff in saltos_a[:2]:
                    m1, s1 = divmod(int(t_ini), 60)
                    m2, s2 = divmod(int(t_fin), 60)
                    problemas.append(f"Salto/desfase audio ({m1}:{s1:02d} -> {m2}:{s2:02d})")

        if problemas:
            return ruta_video, tamano, "CON_ERRORES", " | ".join(problemas)
        return ruta_video, tamano, "OK", "Correcto"

    def _subprocess_flags(self):
        return subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0

    def actualizar_estado_ui(self, texto):
        self.root.after(0, lambda: self.var_estado.set(texto))

    def actualizar_barra(self, valor, texto):
        self.progress["value"] = valor
        self.var_estado.set(texto)

    def finalizar_escaneo_ui(self, mensaje):
        def _reset():
            self.escaneando = False
            self.btn_iniciar.config(state=tk.NORMAL)
            self.btn_reiniciar.config(state=tk.NORMAL)
            self.btn_detener.config(state=tk.DISABLED)
            self.var_estado.set(mensaje)
        self.root.after(0, _reset)

    def al_cerrar(self):
        if self.escaneando:
            if not messagebox.askyesno("Escaneo en curso", "Hay un análisis en marcha. ¿Quieres detenerlo y salir?"):
                return
            self.stop_event.set()
        self.guardar_config()
        self.root.destroy()

if __name__ == "__main__":
    root = TkinterDnD.Tk() if HAS_DND else tk.Tk()
    app = VideoAuditorApp(root)
    root.mainloop()

