from ventana_reescalado import abrir_dialogo_reescalado
from ui_overlay import recargar_tabla
from ventana_comparador import abrir_comparador_dos_videos
import os
import tkinter as tk
from tkinter import ttk
try:
    from tkinterdnd2 import DND_FILES
    HAS_DND = True
except ImportError:
    DND_FILES = None
    HAS_DND = False

from ui_acciones import (
    lanzar_ondas_hilo,
    lanzar_recorte_hilo,
    lanzar_remux_hilo,
    lanzar_reparacion_profunda_hilo,
)
from ui_estadisticas import abrir_ventana_estadisticas
from ui_tray import minimizar_a_tray
from updater import buscar_actualizaciones
from ventanas_ui import abrir_ventana_configuracion, abrir_ventana_diagnostico

def construir_ventana_principal(app):
        main = ttk.Frame(app.root, padding="10")
        main.pack(fill=tk.BOTH, expand=True)
        top = ttk.Frame(main)
        top.pack(fill=tk.X, pady=(0, 8))

        f_rutas = ttk.LabelFrame(top, text="1. Arrastra vídeos para analizar aquí (izq.) o para comparar 2 vídeos (der.)", padding="8")
        f_rutas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=(0, 8))

        app.lista_comparar = []
        app.listbox_rutas = tk.Listbox(f_rutas, height=4, width=32, selectmode=tk.EXTENDED)
        app.listbox_rutas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=(0, 6))

        ov_analiza = tk.Label(
            app.listbox_rutas,
            text="📄\nanaliza",
            font=("Segoe UI", 16, "bold"),
            bg="#1f6feb",
            fg="#ffffff",
            justify=tk.CENTER
        )
        ov_compara = tk.Label(
            app.listbox_rutas,
            text="📄\ncompara",
            font=("Segoe UI", 16, "bold"),
            bg="#d97706",
            fg="#ffffff",
            justify=tk.CENTER
        )

        def _actualizar_overlay_dnd(event):
            w_tot = max(1, app.listbox_rutas.winfo_width())
            x_rel = event.x_root - app.listbox_rutas.winfo_rootx()
            if x_rel < (w_tot / 2.0):
                ov_compara.place_forget()
                ov_analiza.place(relx=0.0, rely=0.0, relwidth=0.5, relheight=1.0)
            else:
                ov_analiza.place_forget()
                ov_compara.place(relx=0.5, rely=0.0, relwidth=0.5, relheight=1.0)

        def _ocultar_overlays_dnd(event=None):
            ov_analiza.place_forget()
            ov_compara.place_forget()

        def _al_soltar_en_caja(event):
            w_tot = max(1, app.listbox_rutas.winfo_width())
            x_rel = event.x_root - app.listbox_rutas.winfo_rootx()
            _ocultar_overlays_dnd()
            if x_rel < (w_tot / 2.0):
                app.al_soltar_archivos(event)
            else:
                app.al_soltar_comparar(event)

        if HAS_DND:
            for w_dnd in (app.listbox_rutas, ov_analiza, ov_compara):
                w_dnd.drop_target_register(DND_FILES)
                w_dnd.dnd_bind("<<DropEnter>>", _actualizar_overlay_dnd)
                w_dnd.dnd_bind("<<DropPosition>>", _actualizar_overlay_dnd)
                w_dnd.dnd_bind("<<DropLeave>>", _ocultar_overlays_dnd)
                w_dnd.dnd_bind("<<Drop>>", _al_soltar_en_caja)

        b_rutas = ttk.Frame(f_rutas)
        b_rutas.pack(side=tk.RIGHT, fill=tk.Y)
        ttk.Button(b_rutas, text="+ Carpeta/Disco", command=app.agregar_ruta).pack(fill=tk.X, pady=1)
        ttk.Button(b_rutas, text="+ Todos los Discos", command=app.agregar_todos_los_discos).pack(fill=tk.X, pady=1)
        ttk.Button(b_rutas, text="- Quitar", command=app.quitar_ruta).pack(fill=tk.X, pady=1)
        ttk.Button(b_rutas, text="⚖️ Comparar 2...", command=app.seleccionar_dos_para_comparar).pack(fill=tk.X, pady=1)

        app.var_porcentaje = tk.StringVar(value="Fast")
        app.var_segundos = tk.StringVar(value="2")
        app.var_hwaccel = tk.StringVar(value="auto")
        app.var_hilos = tk.StringVar(value=str(min(8, os.cpu_count() or 4)))
        app.var_ignorar_micro = tk.BooleanVar(value=True)
        app.var_umbral_audio = tk.StringVar(value="0%")
        app.var_auto_update = tk.BooleanVar(value=True)
        app.var_pct_vocal = tk.StringVar(value="20%")
        app.var_modo_oscuro = tk.BooleanVar(value=False)

        f_ctrl = ttk.LabelFrame(top, text="2. Acciones", padding="8")
        f_ctrl.pack(side=tk.RIGHT, fill=tk.Y, padx=(8, 0))
        f_ctrl.columnconfigure(0, weight=1, uniform="act")
        f_ctrl.columnconfigure(1, weight=1, uniform="act")

        # Columna 1 (4 botones de escaneo/datos + Borrar Progreso abajo)
        app.btn_iniciar = ttk.Button(f_ctrl, text="▶️ Iniciar / Reanudar", command=app.iniciar_escaneo)
        app.btn_iniciar.grid(row=0, column=0, padx=3, pady=2, sticky="ew")
        app.btn_detener = ttk.Button(f_ctrl, text="⏸️ Pausar / Detener", command=app.detener_escaneo, state=tk.DISABLED)
        app.btn_detener.grid(row=1, column=0, padx=3, pady=2, sticky="ew")
        ttk.Button(f_ctrl, text="✨ Reescalar Vídeo", command=lambda: abrir_dialogo_reescalado(app)).grid(row=2, column=0, padx=3, pady=2, sticky="ew")
        ttk.Button(f_ctrl, text="📄 Exportar CSV", command=app.exportar_csv).grid(row=3, column=0, padx=3, pady=2, sticky="ew")
        app.btn_reiniciar = ttk.Button(f_ctrl, text="🗑️ Borrar Progreso", command=app.borrar_progreso)
        app.btn_reiniciar.grid(row=4, column=0, padx=3, pady=(4, 1), sticky="ew")
        ttk.Button(f_ctrl, text="📊 Estadísticas", command=lambda: abrir_ventana_estadisticas(app)).grid(row=4, column=1, padx=3, pady=(4, 1), sticky="ew")

        # Columna 2 (4 botones de configuración y ventana)
        ttk.Button(f_ctrl, text="⚙️ Configuración", command=lambda: abrir_ventana_configuracion(app)).grid(row=0, column=1, padx=3, pady=2, sticky="ew")
        ttk.Button(f_ctrl, text="🌐 Buscar Actualizaciones", command=lambda: buscar_actualizaciones(app, silencioso=False)).grid(row=1, column=1, padx=3, pady=2, sticky="ew")
        ttk.Button(f_ctrl, text="🗕 Minimizar al Tray", command=lambda: minimizar_a_tray(app)).grid(row=2, column=1, padx=3, pady=2, sticky="ew")
        app.btn_tema = ttk.Button(f_ctrl, text="🌙 Modo Oscuro", command=app.alternar_modo_oscuro)
        app.btn_tema.grid(row=3, column=1, padx=3, pady=2, sticky="ew")

        f_prog = ttk.Frame(main)
        f_prog.pack(fill=tk.X, pady=(0, 8))
        app.var_estado = tk.StringVar(value="Listo.")
        ttk.Label(f_prog, textvariable=app.var_estado, font=("Segoe UI", 9, "bold")).pack(anchor="w")
        app.progress = ttk.Progressbar(f_prog, mode="determinate")
        app.progress.pack(fill=tk.X, pady=(4, 0))

        f_tab = ttk.LabelFrame(main, text="Archivos con problemas (Doble clic: abrir | Clic derecho: opciones)", padding="5")
        f_tab.pack(fill=tk.BOTH, expand=True)

        f_busq = ttk.Frame(f_tab)
        f_busq.pack(fill=tk.X, pady=(0, 5))

        app.var_busqueda_txt = tk.StringVar(value="")
        app.var_filtro_dano = tk.StringVar(value="Todos")
        app.var_conteo_busq = tk.StringVar(value="")

        ttk.Label(f_busq, text="🔍 Buscar:").pack(side=tk.LEFT, padx=(0, 4))
        ent_busq = ttk.Entry(f_busq, textvariable=app.var_busqueda_txt, width=34)
        ent_busq.pack(side=tk.LEFT, padx=(0, 10))

        ttk.Label(f_busq, text="Tipo de daño:").pack(side=tk.LEFT, padx=(0, 4))
        cb_dano = ttk.Combobox(
            f_busq,
            textvariable=app.var_filtro_dano,
            width=24,
            state="readonly",
            values=(
                "Todos",
                "Audio incompleto",
                "Post-audio / Créditos",
                "Error EBML / Cabecera",
                "Error de audio / códec",
                "Error de vídeo / frames",
                "Timeout / Lectura",
            ),
        )
        cb_dano.pack(side=tk.LEFT, padx=(0, 6))

        def _limpiar_busq():
            app.var_busqueda_txt.set("")
            app.var_filtro_dano.set("Todos")

        ttk.Button(f_busq, text="✖ Limpiar", command=_limpiar_busq, width=9).pack(side=tk.LEFT, padx=(0, 8))
        ttk.Label(f_busq, textvariable=app.var_conteo_busq, font=("Segoe UI", 8, "bold"), foreground="#1f77b4").pack(side=tk.RIGHT)

        _timer_busq = [None]
        def _al_cambiar_busq(*args):
            if _timer_busq[0] is not None:
                try: app.root.after_cancel(_timer_busq[0])
                except Exception: pass
            _timer_busq[0] = app.root.after(140, lambda: recargar_tabla(app))

        app.var_busqueda_txt.trace_add("write", _al_cambiar_busq)
        app.var_filtro_dano.trace_add("write", _al_cambiar_busq)

        app.tree = ttk.Treeview(f_tab, columns=("estado", "tamano", "duracion", "ruta", "detalle"), show="headings")
        for col, txt, w in (("estado", "Estado", 115), ("tamano", "Tamaño", 85), ("duracion", "Duración (V / A / %)", 165), ("ruta", "Ruta del Archivo", 370), ("detalle", "Detalle del Fallo", 340)):
            app.tree.heading(col, text=txt, command=lambda c=col: app.ordenar_columna(c, False))
            app.tree.column(col, width=w, anchor="center" if col in ("estado", "duracion") else ("e" if col == "tamano" else "w"))
        sy = ttk.Scrollbar(f_tab, orient=tk.VERTICAL, command=app.tree.yview)
        app.tree.configure(yscrollcommand=sy.set)
        app.tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        sy.pack(side=tk.RIGHT, fill=tk.Y)
        app.tree.bind("<Double-1>", app.abrir_video_seleccionado)
        app.tree.bind("<Button-3>", app.mostrar_menu_contextual)
        app.tree.bind("<Control-a>", app.seleccionar_todo_tree)
        app.tree.bind("<Control-A>", app.seleccionar_todo_tree)
        app.tree.bind("<Shift-Home>", lambda e: app.extender_seleccion_teclado("home"))
        app.tree.bind("<Shift-End>", lambda e: app.extender_seleccion_teclado("end"))
        app.tree.bind("<Shift-Prior>", lambda e: app.extender_seleccion_teclado("pgup"))
        app.tree.bind("<Shift-Next>", lambda e: app.extender_seleccion_teclado("pgdn"))
        app.tree.bind("<Shift-Up>", lambda e: app.extender_seleccion_teclado("up"))
        app.tree.bind("<Shift-Down>", lambda e: app.extender_seleccion_teclado("down"))

        app.menu = tk.Menu(app.root, tearoff=0)
        app.menu.add_command(label="📂 Abrir ubicación", command=app.abrir_ubicacion)
        app.menu.add_command(label="▶ Reproducir vídeo", command=lambda: app.abrir_video_seleccionado(None))
        app.menu.add_command(label="📋 Copiar problema(s) al portapapeles", command=app.copiar_problemas_seleccionados)
        app.menu.add_command(label="📊 Ver gráfica de ondas", command=lambda: lanzar_ondas_hilo(app, [app._ruta_sel()]) if app._ruta_sel() else None)
        app.menu.add_separator()

        submenu_analisis = tk.Menu(app.menu, tearoff=0)
        submenu_analisis.add_command(label="🔬 Análisis profundo (inspección de flujos)", command=lambda: abrir_ventana_diagnostico(app.root, app._ruta_sel()) if app._ruta_sel() else None)
        submenu_analisis.add_separator()
        submenu_analisis.add_command(label="🔄 Reanálisis estándar (configuración actual)", command=app.reanalizar_seleccionado)
        submenu_analisis.add_command(label="🎬 Reanálisis avanzado escenas post-créditos (% negro y tramos)", command=app.reanalizar_postcreditos_seleccionado)
        app.menu.add_cascade(label="🔍 Análisis", menu=submenu_analisis)

        submenu_reparar = tk.Menu(app.menu, tearoff=0)
        submenu_reparar.add_command(label="✂ Recortar vídeo sobrante", command=lambda: lanzar_recorte_hilo(app, [app._ruta_fila(i) for i in app.tree.selection()]))
        submenu_reparar.add_command(label="🩹 Pegar audio (rellenar pista incompleta)", command=lambda: app.iniciar_pegar_audio(app._ruta_sel()) if app._ruta_sel() else None)
        submenu_reparar.add_command(label="🔊 Comparar / Eliminar pistas duplicadas", command=app.comparar_pistas_seleccionado)
        submenu_reparar.add_separator()
        submenu_reparar.add_command(label="📦 Remuxear contenedor limpio (-c copy, sin capítulos rotos)", command=lambda: lanzar_remux_hilo(app, [app._ruta_fila(i) for i in app.tree.selection()]))
        submenu_reparar.add_command(label="🔧 Reparar vídeos muy rotos (reconstrucción profunda)", command=lambda: lanzar_reparacion_profunda_hilo(app, [app._ruta_fila(i) for i in app.tree.selection()]))
        app.menu.add_cascade(label="🔧 Reparar", menu=submenu_reparar)

        app.menu.add_separator()
        app.menu.add_command(label="🙈 Ignorar archivo(s)", command=app.ignorar_seleccionado)
        app.menu.add_command(label="📁 Ignorar directorio completo", command=app.ignorar_directorio_seleccionado)
