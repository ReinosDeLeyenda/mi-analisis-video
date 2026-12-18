# Auditor de Vídeos Corruptos (GPU + Multihilo)

Aplicación de escritorio en **Python + Tkinter** diseñada para auditar bibliotecas de vídeo de gran tamaño (miles de archivos en discos locales o unidades de red), detectar fallos reales de decodificación, desincronizaciones o pistas cortadas, y reparar contenedores sin recodificar (`-c copy`) conservando copias de seguridad `.bak`.

---

## Características Principales

### Auditoría y Detección Inteligente
* **Muestreo configurable (`Fast`, `10%`, `20%`, `30%`, `50%`, `100%`) y aceleración por hardware (`auto`, `d3d11va`, `vulkan`, `cuda`, `vaapi`, `videotoolbox`, `none`):** Escaneo multihilo rápido con progreso en tiempo real e indicadores visuales en botones (**Escaneando...** en verde / **Pausar / Detener** en rojo).
* **Detección de pistas de audio incompletas y tramos post-audio:** Compara la duración real de cada pista de audio frente al vídeo, analiza el contenido posterior (negro tras créditos vs. imagen activa) y ofrece un **Reanálisis avanzado de escenas post-créditos** que calcula el porcentaje exacto de negro y los intervalos.
* **Buscador instantáneo en tiempo real:** Barra de búsqueda sobre la tabla principal con filtrado en vivo por **título/ruta** y desplegable por **tipo de daño** (*Audio incompleto*, *Post-audio / Créditos*, *Error EBML / Cabecera*, *Error de audio / códec*, *Error de vídeo / frames*, *Timeout / Lectura*).
* **Filtrado de micro-errores y falsos positivos:** Oculta avisos benignos de códecs antiguos (AAC Parametric Stereo, referencias rotas de capítulos QuickTime, etc.) y permite configurar un umbral de tolerancia de audio corto (`0%` a `20%`).
* **Persistencia en SQLite (`progreso_auditor.db`):** Guarda el historial de archivos analizados e ignorados para pausar y reanudar escaneos en cualquier momento.

### Comparador de 2 Vídeos y Asistente de Trasplante MKV
* **Zona dual Drag & Drop:** Arrastra archivos a la mitad izquierda (**analiza**) para añadirlos al escáner, o arrastra 2 vídeos a la mitad derecha (**compara**) para abrir el **Comparador Técnico y Visual**.
* **Comparación vocal cruzada (`10%` - `100%`):** Extrae muestras paralelas en la banda vocal (`300-3400 Hz`) con alineación automática de desfase y compensación de *PAL Speedup* (`25 fps` vs `23.976 fps`) para verificar si dos archivos comparten el mismo doblaje/idioma.
* **Gráficas de ondas interactivas:** Visualización lado a lado de la actividad de vídeo y las formas de onda de todas las pistas de audio con zoom, arrastre y marcas de corte.
* **Trasplante de pistas y montaje MKV (`Trasplantar pistas / montar MKV...`):** Combina la pista de vídeo de mayor calidad con audios, subtítulos, fuentes adjuntas y capítulos de cualquiera de los dos archivos sin recodificar (`-c copy`).

### Herramientas de Reparación Segura (con respaldo `.bak`)
* **Recorte de metraje sobrante:** Elimina tramos finales en negro o contenedor inflado tras verificar previamente que no se destruya imagen activa.
* **Relleno inteligente de audio incompleto (`Pegar audio`):** Completa una pista de audio cortada utilizando otra pista completa del mismo archivo (con selector inteligente por idioma, música y códec).
* **Comparador y eliminador de pistas duplicadas:** Detecta pistas de audio idénticas y permite eliminar las redundantes sin recodificar.
* **Remux limpio de contenedor (`Remuxear contenedor limpio`):** Reempaqueta el archivo (`-c copy -map_chapters -1`) eliminando referencias corruptas de capítulos QuickTime/MP4.
* **Reconstrucción profunda con MKVToolNix (`mkvmerge`):** Reconstruye marcas de tiempo y B-frames en archivos MKV con cabeceras EBML dañadas, rescatando audios, subtítulos y fuentes.

### Gestión, Estadísticas y Multiplataforma
* **Gestor visual de ignorados:** Consulta y restaura archivos individuales ignorados o edita con doble clic las rutas de directorios ignorados (mostrando cuántos archivos afecta cada carpeta).
* **Estadísticas avanzadas:** Desglose por unidad/disco, códecs, resoluciones, duración total de la biblioteca y exportación a CSV.
* **Descarga automática de dependencias y actualizaciones:** Detecta e instala automáticamente `ffmpeg`, `ffprobe` y `mkvmerge` en Windows, e incluye comprobación de nuevas versiones desde GitHub Releases.

---

## Arquitectura Modular del Proyecto

```text
mi-analisis-video/
├── mi-analisis-video.py        # Punto de entrada, ciclo de vida y motor multihilo
├── config_db.py                # Persistencia SQLite, configuración JSON y reglas de filtrado
├── ffmpeg_setup.py             # Detección y descarga automática de FFmpeg y MKVToolNix
├── updater.py                  # Comprobación de actualizaciones en GitHub Releases
├── motor_ffmpeg.py             # Núcleo de auditoría y decodificación FFmpeg/FFprobe
├── motor_streams.py            # Inspección de flujos, saltos y análisis post-créditos
├── motor_audio.py              # Huellas vocales, comparación de idiomas y pista donante
├── motor_ondas.py              # Generación de formas de onda y mapas de vídeo activo
├── utilidades_reparacion.py    # Validación estricta post-reparación y copias .bak seguras
├── ui_ventana_principal.py     # Interfaz principal, zona dual Drag & Drop y buscador
├── ui_tabla.py                 # Gestión de tabla, menú contextual y acciones de archivo
├── ui_overlay.py               # Overlays de progreso, tooltips y filtrado de tabla
├── ui_tema.py                  # Paletas de tema claro/oscuro y estilos de botones
├── ui_tray.py                  # Minimizado a la bandeja del sistema (System Tray)
├── ui_estadisticas.py          # Ventana de estadísticas avanzadas de la biblioteca
├── ui_acciones.py              # Fachada unificada de acciones en segundo plano
├── ui_acciones_analisis.py     # Hilos de ondas, reanálisis estándar y post-créditos
├── ui_acciones_audio.py        # Hilos de pegado de audio y borrado de pistas duplicadas
├── ui_acciones_recorte.py      # Hilos de recorte de vídeo sobrante y remux limpio
├── ui_acciones_profunda.py     # Hilo de reconstrucción profunda con mkvmerge
├── ventanas_ui.py              # Ventanas de Configuración, Diagnóstico e Ignorados
├── ventana_ondas.py            # Visor interactivo de ondas con zoom y arrastre
├── ventana_comparador.py       # Comparador técnico y visual lado a lado de 2 vídeos
└── ventana_trasplante.py       # Asistente gráfico de montaje y trasplante MKV
```

---

## Requisitos y Ejecución desde Código Fuente

1. **Python 3.10 o superior** (con `tkinter` incluido).
2. Instalar dependencias opcionales de interfaz (arrastrar y soltar, imágenes y bandeja del sistema):
   ```bash
   pip install tkinterdnd2 pillow pystray
   ```
3. Ejecutar la aplicación:
   ```bash
   python mi-analisis-video.py
   ```
   *(En Windows, si `ffmpeg.exe`, `ffprobe.exe` o `mkvmerge.exe` no están en el sistema, la propia aplicación ofrecerá descargarlos automáticamente al iniciar).*

