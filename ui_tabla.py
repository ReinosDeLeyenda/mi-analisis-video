from ui_acciones import (
    lanzar_comparar_eliminar_pistas_hilo,
    lanzar_ondas_hilo,
    lanzar_pegar_audio_hilo,
    lanzar_reanalisis_hilo,
    lanzar_reanalisis_postcreditos_hilo,
    lanzar_recorte_hilo,
    lanzar_reparacion_profunda_hilo,
)
from ui_overlay import recargar_tabla
import csv
import os
import subprocess
import sys
import tkinter as tk
from tkinter import filedialog, messagebox
from config_db import censurar_ruta, debe_ocultar_detalle, formatear_duracion_columna, formatear_tamano
from ui_tema import aplicar_tema

from config_db import debe_ocultar_detalle, formatear_duracion_columna, formatear_tamano
from ui_tema import aplicar_tema
import subprocess
import sys

def _abrir_ruta_sistema(ruta, seleccionar_archivo=False):
    if not ruta or not os.path.exists(ruta):
        return False
    if sys.platform.startswith("win"):
        if seleccionar_archivo and os.path.isfile(ruta):
            subprocess.Popen(["explorer", "/select,", os.path.normpath(ruta)])
        else:
            os.startfile(ruta)
    elif sys.platform == "darwin":
        subprocess.Popen(["open", "-R", ruta] if seleccionar_archivo else ["open", ruta])
    else:
        subprocess.Popen(["xdg-open", os.path.dirname(ruta) if seleccionar_archivo else ruta])
    return True

def abrir_video_seleccionado(app, ev):
    r = app._ruta_sel()
    if not r:
        return
    if os.path.exists(r):
        _abrir_ruta_sistema(r, seleccionar_archivo=False)
        return
    carpeta = os.path.dirname(r)
    if carpeta and os.path.isdir(carpeta):
        if messagebox.askyesno(
            "Archivo no encontrado",
            f"El vídeo ya no está en esa ruta (puede haber sido movido o borrado):\n{censurar_ruta(r)}\n\n¿Quieres abrir la carpeta donde estaba situado?"
        ):
            _abrir_ruta_sistema(carpeta, seleccionar_archivo=False)
    else:
        messagebox.showwarning(
            "Archivo y carpeta no disponibles",
            f"No se encuentra el archivo ni su unidad/carpeta:\n{censurar_ruta(r)}"
        )

def iniciar_recortar_video(app, rutas):
        if rutas: lanzar_recorte_hilo(app, rutas)

def iniciar_pegar_audio(app, ruta):
    if not ruta or not os.path.exists(ruta):
        messagebox.showwarning("Archivo no disponible", "El archivo seleccionado ya no existe o la unidad está desconectada.")
        return
    lanzar_pegar_audio_hilo(app, ruta)

def reanalizar_seleccionado(app):
        sel = app.tree.selection()
        if sel: lanzar_reanalisis_hilo(app, [(i, app._ruta_fila(i)) for i in sel])

def ignorar_directorio_seleccionado(app):
        sel = app.tree.selection()
        if not sel: return
        dirs_nuevos = set()
        for iid in sel:
            r = app._ruta_fila(iid)
            d = os.path.normpath(os.path.dirname(r))
            if d and os.path.exists(d):
                dirs_nuevos.add(d)
        if not dirs_nuevos: return
        lista_str = "\n".join(censurar_ruta(d) for d in sorted(dirs_nuevos))
        if not messagebox.askyesno("Ignorar directorio(s)", f"¿Ocultar todos los archivos actuales y omitir en futuros escaneos estos directorios?\n\n{lista_str}"):
            return
        actuales = list(app.config.get("carpetas_ignoradas", list()))
        for d in dirs_nuevos:
            if d not in actuales:
                actuales.append(d)
        app.config["carpetas_ignoradas"] = actuales
        app.guardar_config_actual()
        app.var_auto_update.set(bool(app.config.get("auto_update", True)))
        app.var_muestras_vocales.set(int(app.config.get("muestras_vocales", 5) or 5))
        app.var_modo_oscuro.set(bool(app.config.get("modo_oscuro", False)))
        aplicar_tema(app)
        recargar_tabla(app)
        app.var_estado.set(f"Directorio(s) ignorados: {len(dirs_nuevos)}")

def ignorar_seleccionado(app):
        for iid in list(app.tree.selection()):
            r = app._ruta_fila(iid)
            app.db.guardar_resultado(r, os.path.getsize(r) if os.path.exists(r) else -1, "IGNORADO", "Ignorado manualmente")
            app.tree.delete(iid)

def exportar_csv(app):
        umb_a = int(str(app.var_umbral_audio.get()).replace("%", "") or 0)
        filas = [(v[1], formatear_tamano(v[0]), formatear_duracion_columna(v[2]), censurar_ruta(k), v[2]) for k, v in app.db.obtener_analizados().items() if v[1] not in ("OK", "IGNORADO") and not debe_ocultar_detalle(v[2], app.var_ignorar_micro.get(), umb_a)]
        if not filas: return
        d = filedialog.asksaveasfilename(defaultextension=".csv", filetypes=[("CSV", "*.csv")], initialfile="reporte.csv")
        if d:
            with open(d, "w", newline="", encoding="utf-8-sig") as f:
                w = csv.writer(f, delimiter=";")
                w.writerow(["Estado", "Tamaño", "Duración (V / A / %)", "Ruta", "Detalle"])
                w.writerows(filas)

def seleccionar_todo_tree(app, event=None):
        hijos = app.tree.get_children("")
        if hijos:
            app.tree.selection_set(hijos)
        return "break"

def extender_seleccion_teclado(app, modo):
        hijos = list(app.tree.get_children(""))
        if not hijos:
            return "break"
        actual = app.tree.focus() or (app.tree.selection()[0] if app.tree.selection() else hijos[0])
        try:
            idx_ini = hijos.index(actual)
        except ValueError:
            idx_ini = 0

        if modo == "home":
            idx_fin = 0
        elif modo == "end":
            idx_fin = len(hijos) - 1
        elif modo == "pgup":
            salto = max(1, int(app.tree.winfo_height() // 22) - 1)
            idx_fin = max(0, idx_ini - salto)
        elif modo == "up":
            idx_fin = max(0, idx_ini - 1)
        elif modo == "down":
            idx_fin = min(len(hijos) - 1, idx_ini + 1)
        elif modo == "pgdn":
            salto = max(1, int(app.tree.winfo_height() // 22) - 1)
            idx_fin = min(len(hijos) - 1, idx_ini + salto)
        else:
            return "break"

        lo, hi = min(idx_ini, idx_fin), max(idx_ini, idx_fin)
        app.tree.selection_add(hijos[lo:hi + 1])
        destino = hijos[idx_fin]
        app.tree.focus(destino)
        app.tree.see(destino)
        return "break"

def comparar_pistas_seleccionado(app):
    r = app._ruta_sel()
    if not r:
        return
    if not os.path.exists(r):
        messagebox.showwarning("Archivo no disponible", "El archivo seleccionado ya no existe o la unidad está desconectada.")
        return
    lanzar_comparar_eliminar_pistas_hilo(app, r)

def al_soltar_comparar(app, event):
    from config_db import EXTENSIONES
    from pathlib import Path
    from ventana_comparador import abrir_comparador_dos_videos
    raw = event.data or ""
    rutas = [r.strip("{}") for r in app.root.tk.splitlist(raw)]
    vids = [os.path.normpath(r) for r in rutas if os.path.isfile(r) and Path(r).suffix.lower() in EXTENSIONES]
    if not vids:
        messagebox.showwarning("Archivo no válido", "Arrastra archivos de vídeo compatibles para comparar.")
        return
    for v in vids:
        if v not in app.lista_comparar:
            app.lista_comparar.append(v)
    if len(app.lista_comparar) > 2:
        app.lista_comparar = app.lista_comparar[-2:]
    if len(app.lista_comparar) == 1:
        app.var_estado.set(f"Comparador [1/2]: {os.path.basename(app.lista_comparar[0])} — arrastra 1 vídeo más a la derecha.")
    elif len(app.lista_comparar) == 2:
        v1, v2 = app.lista_comparar[0], app.lista_comparar[1]
        app.lista_comparar.clear()
        app.var_estado.set("Comparando 2 vídeos...")
        abrir_comparador_dos_videos(app, v1, v2)

def seleccionar_dos_para_comparar(app):
    from ventana_comparador import abrir_comparador_dos_videos
    archivos = filedialog.askopenfilenames(
        title="Selecciona exactamente 2 vídeos para comparar",
        filetypes=[("Vídeos", "*.mkv *.mp4 *.avi *.mov *.wmv *.flv *.webm *.m4v *.ts"), ("Todos", "*.*")]
    )
    if not archivos:
        return
    if len(archivos) != 2:
        messagebox.showinfo("Selecciona 2 archivos", "Por favor, selecciona exactamente 2 vídeos (manteniendo Ctrl o Shift).")
        return
    abrir_comparador_dos_videos(app, archivos[0], archivos[1])
def mostrar_menu_contextual(app, ev):
    f = app.tree.identify_row(ev.y)
    if f:
        if f not in app.tree.selection():
            app.tree.selection_set(f)
        app.menu.tk_popup(ev.x_root, ev.y_root)

def abrir_ubicacion(app):
    r = app._ruta_sel()
    if not r:
        return
    if os.path.exists(r):
        _abrir_ruta_sistema(r, seleccionar_archivo=True)
        return
    carpeta = os.path.dirname(r)
    if carpeta and os.path.isdir(carpeta):
        _abrir_ruta_sistema(carpeta, seleccionar_archivo=False)
        app.actualizar_estado_ui(f"ℹ️ El archivo ya no existe; abierta su carpeta: {censurar_ruta(carpeta)}")
    else:
        messagebox.showwarning(
            "Ruta no disponible",
            f"Ni el archivo ni su carpeta existen actualmente:\n{censurar_ruta(r)}"
        )

def copiar_problemas_seleccionados(app):
    sel = app.tree.selection()
    if not sel:
        return
    lineas = []
    for iid in sel:
        vals = app.tree.item(iid, "values")
        ruta_real = app._ruta_fila(iid)
        if len(vals) >= 5:
            lineas.append(f"{vals[0]} | {vals[1]} | {vals[2]} | {ruta_real} | {vals[4]}")
    if lineas:
        app.root.clipboard_clear()
        app.root.clipboard_append("\n".join(lineas))
        app.actualizar_estado_ui(f"📋 Copiado(s) {len(lineas)} problema(s) al portapapeles.")

def reanalizar_postcreditos_seleccionado(app):
    sel = app.tree.selection()
    if sel:
        lanzar_reanalisis_postcreditos_hilo(app, [(i, app._ruta_fila(i)) for i in sel])
