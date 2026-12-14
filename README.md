# 🎬 Auditor de Vídeos Corruptos (GPU + Multihilo)

Aplicación de escritorio en Python con interfaz gráfica para analizar grandes colecciones de vídeo en discos duros locales, unidades USB, unidades de red y rutas UNC en busca de corrupción real, pistas de audio faltantes, montajes incompletos o saltos temporales.

---

## ✨ Características Principales

* **Análisis Ultrarrápido por Muestreo (%):** Permite elegir entre revisar solo cabeceras/pistas (`0%`), realizar saltos distribuidos a lo largo de la duración (`5%`, `10%`, `20%`, `25%`, `50%`) o escanear el archivo completo (`100%`).
* **Aceleración por Hardware (GPU) con Respaldo Automático:** Soporta `auto`, `cuda` (NVIDIA), `d3d11va` (Windows), `vaapi` (Linux) y `videotoolbox` (macOS). Si un códec antiguo (como Xvid/DivX en `.avi`) no es compatible con la GPU, cambia automáticamente a CPU sin generar falsos positivos.
* **Multihilo Real:** Procesa múltiples archivos en paralelo manteniendo la interfaz fluida.
* **Progreso y Configuración Persistentes:**
  * Guarda las carpetas seleccionadas y parámetros en `config_auditor.json`.
  * Registra cada archivo verificado (junto con su tamaño en bytes) en una base de datos SQLite (`progreso_auditor.db`) para pausar, cerrar y reanudar escaneos de terabytes exactamente donde se quedaron.
* **Detección Avanzada de Fallos Reales:**
  * Vídeos truncados o ilegibles (`File ended prematurely`, errores críticos de decodificación).
  * Archivos sin pista de vídeo o sin pista de audio.
  * **Pistas de audio incompletas:** Detecta montajes defectuosos donde la pista de audio dura más de 2 minutos menos que el vídeo.
  * **Saltos temporales (`keyframes`):** Detecta huecos bruscos en las marcas de tiempo (ej. saltos de varios minutos en mitad de un episodio).
  * **Contenedores RAR camuflados (`AVISO_RAR`):** Identifica archivos `.rar` renombrados a `.avi`/`.mkv` para poder extraerlos y hacerlos compatibles con cualquier reproductor o TV.
  * **Filtro de micro-errores de audio:** Opción activable para ignorar chasquidos imperceptibles de 1 solo paquete (24–32 ms).
* **Arrastrar y Soltar Prioritario + Gráfica de Ondas (Waveform):**
  * Arrastra cualquier vídeo sobre el panel superior para analizarlo al instante y visualizar su **gráfica de ondas por pista de audio** con regla de minutos y marcas rojas/naranjas en cortes o saltos.
* **Herramientas de Gestión en Tabla:**
  * Doble clic para reproducir el vídeo.
  * Clic derecho para **Abrir ubicación** en el explorador, **Reproducir**, **Ver gráfica de ondas** o **Reanalizar** tras reparar un archivo.
  * Censura automática de rutas dentro de carpetas de usuario (`~\...`) para compartir capturas con privacidad.
  * Exportación de errores a **CSV**.

---

## 📦 Descarga e Instalación (Releases)

Puedes descargar el ejecutable compilado para tu sistema operativo desde la sección **[Releases](../../releases)**:

* **Windows:** `mi-analisis-video-windows.exe`
  * *Opcional:* Si no tienes FFmpeg instalado en tu sistema, descarga **`ffmpeg-windows-x64.zip`** desde el mismo Release y descomprime `ffmpeg.exe` y `ffprobe.exe` en la misma carpeta que el `.exe` (o añádelos al `PATH`).
* **Linux:** `mi-analisis-video-linux` (ejecuta `chmod +x mi-analisis-video-linux` antes de abrirlo; requiere `ffmpeg` instalado).
* **macOS:** `mi-analisis-video-macos.zip` (descomprime la `.app`; requiere `ffmpeg` instalado vía Homebrew: `brew install ffmpeg`).

---

## 🛠️ Ejecución desde el Código Fuente

### Requisitos
1. **Python 3.8+**
2. **FFmpeg y FFprobe** instalados y accesibles en el `PATH` del sistema.
3. Librería `tkinterdnd2` (para soporte de arrastrar y soltar):

```bash
pip install -r requirements.txt
```

### Iniciar la aplicación

```bash
python mi-analisis-video.py
```

---

## 🚀 Compilación Automática (GitHub Actions)

El repositorio incluye un flujo de trabajo en `.github/workflows/build-release.yml` que compila automáticamente los ejecutables para **Windows, Linux y macOS** y publica una nueva Release cada vez que se realiza un *commit* cuyo mensaje contenga `version x.x.x`:

```bash
git add .
git commit -m "version 1.2.0"
git push
```
