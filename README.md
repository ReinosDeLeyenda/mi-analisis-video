# 🎬 Auditor de Vídeos Corruptos (GPU + Multihilo)

Herramienta gráfica de escritorio en Python diseñada para auditar bibliotecas multimedia masivas (más de 100.000 archivos), detectar corrupción física o desincronización de pistas y reparar contenedores sin recodificar ni perder calidad.

---

## ✨ Características Principales

### 🔍 Detección y Diagnóstico Inteligente
* **Modo de muestreo `Fast` (por defecto):** Analiza cabecera, duración de cada pista, fotogramas iniciales (`0%`) y tramo final (`98%`) con recomprobación automática *Open-GOP* para eliminar falsos positivos.
* **Conteo real de fotogramas (`ffprobe -count_packets`):** Distingue si una discrepancia de duración se debe a una pista de audio cortada o a una cabecera de vídeo con duración falsa (ej. capítulos de 23 min declarados como 60 min).
* **Análisis visual post-audio (`blackframe`):** Comprueba si el tramo posterior al corte del audio es pantalla en negro (recortable) o imagen activa (evitando recortes accidentales).
* **Filtro porcentual de audio corto (`0%` – `20%`) y micro-errores:** Oculta en tiempo real avisos imperceptibles de 1 paquete o diferencias mínimas de créditos finales sin volver a escanear.
* **Diagnóstico Profundo (100%):** Decodifica el archivo completo de principio a fin mostrando un informe cronológico detallado en `HH:MM:SS`.
* **Gráfica de Ondas interactiva:** Visualiza todas las pistas de audio simultáneamente con redimensionado dinámico, **zoom centrado en el cursor** (rueda del ratón), arrastre y detección de saltos de tiempo.

### 🛠️ Reparación sin Pérdida de Calidad (`-c copy`)
* **Recortar vídeo sobrante:** Elimina metraje muerto tras el fin del audio con verificación automática de duración resultante y alerta de seguridad si detecta imagen activa.
* **Reparación Profunda (reconstrucción de flujo):** Extrae el vídeo a flujo elemental crudo (`.h264`/`.hevc`), reconstruye marcas de tiempo limpias, conserva las pistas de audio y sanea los subtítulos (`.ass`/`.srt`) eliminando marcas de tiempo corruptas.
* **Pegar audio (rellenar pista incompleta):** Completa los minutos finales faltantes de una pista de audio usando otra pista íntegra del mismo archivo.

### 🖥️ Interfaz y Productividad
* **Persistencia SQLite (`progreso_auditor.db`):** Guarda el progreso archivo por archivo permitiendo pausar, reanudar o cerrar en cualquier momento sin perder el trabajo realizado.
* **Gestión avanzada de resultados:** Columnas ordenables (`Estado`, `Tamaño`, `Duración V / A / %`, `Ruta`, `Detalle`), arrastrar y soltar (*Drag & Drop*), ignorar archivos o **directorios completos**, exportación a CSV y copia rápida al portapapeles.
* **Modo Oscuro / Claro:** Cambio instantáneo con persistencia de preferencias.
* **Minimizar al Tray:** Ejecución silenciosa en segundo plano en la bandeja del sistema.
* **Gestión automática de FFmpeg y Actualizaciones:** Descarga y descomprime `ffmpeg.exe` y `ffprobe.exe` automáticamente en Windows si no están instalados, e incluye buscador manual y automático de nuevas versiones en GitHub Releases.

---

## 🧩 Arquitectura Modular del Proyecto

```text
mi-analisis-video/
├── mi-analisis-video.py   # Interfaz principal, tabla, eventos y control de hilos
├── config_db.py           # Persistencia SQLite, configuración JSON, filtros y formateadores
├── motor_ffmpeg.py        # Escaneo FFmpeg/FFprobe, conteo de frames, blackframe y ondas
├── ventanas_ui.py         # Ventanas de Ondas (con zoom), Diagnóstico Profundo y Configuración
├── ui_acciones.py         # Hilos de recorte, pegado de audio, reparación profunda y reanálisis
├── ui_overlay.py          # Overlay modal de progreso, ToolTips y recarga de tabla
├── ui_tema.py             # Gestor de temas (Modo Oscuro y Modo Claro)
├── ui_tray.py             # Integración con la bandeja del sistema (System Tray)
├── ffmpeg_setup.py        # Detección, descarga con barra de progreso y extracción de FFmpeg
└── updater.py             # Buscador de actualizaciones conectado a GitHub Releases
```

---

## 🚀 Instalación y Uso

### 1. Ejecución desde código fuente (Python 3.10+)
```bash
pip install -r requirements.txt
python mi-analisis-video.py
```

### 2. Ejecutable portable (sin instalar Python)
Descarga el binario compilado para tu sistema operativo desde la sección **[Releases](https://github.com)**. En Windows, si no tienes `ffmpeg` en el sistema, la propia aplicación te ofrecerá descargarlo y descomprimirlo automáticamente al iniciar.
