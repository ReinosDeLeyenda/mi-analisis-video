import os
import sys
import time
import math
import sqlite3
import asyncio
import threading
import configparser
import tkinter as tk
from tkinter import ttk, filedialog, messagebox
from PIL import Image, ImageDraw
import pystray
from watchdog.observers import Observer
from watchdog.events import FileSystemEventHandler
from telethon import TelegramClient

# --- RUTAS BASE (Compatible con PyInstaller .exe) ---
if getattr(sys, 'frozen', False):
    BASE_DIR = os.path.dirname(sys.executable)
else:
    BASE_DIR = os.path.dirname(os.path.abspath(__file__))

CONFIG_FILE = os.path.join(BASE_DIR, 'config.conf')
DB_FILE = os.path.join(BASE_DIR, 'backup_history.db')
SESSION_FILE = os.path.join(BASE_DIR, 'userbot_session')

# --- ANONIMIZACIÓN Y EXPANSIÓN DE RUTAS DE USUARIO ---
def anonymize_path(path):
    """Convierte C:\\Users\\TuNombre\\Documents en ~\\Documents"""
    if not path:
        return path
    norm_path = os.path.normpath(path)
    home_dir = os.path.normpath(os.path.expanduser('~'))
    if norm_path.lower() == home_dir.lower():
        return '~'
    if norm_path.lower().startswith(home_dir.lower() + os.sep):
        return '~' + norm_path[len(home_dir):]
    return norm_path

def resolve_path(path):
    """Expande ~\\Documents a la ruta real del sistema para operar con ella"""
    if not path:
        return path
    return os.path.normpath(os.path.expanduser(os.path.expandvars(path)))

# --- CONFIGURACIÓN GLOBAL ---
config = configparser.ConfigParser()
if not os.path.exists(CONFIG_FILE):
    config['TELEGRAM'] = {
        'api_id': '12345678',
        'api_hash': 'tu_api_hash_aqui',
        'phone': '+34600000000',
        'target_chat': 'me',
        'is_premium': 'false'
    }
    config['BACKUP'] = {
        'watch_paths': '',
        'settle_time': '5',
        'media_store_mode': 'true'
    }
    with open(CONFIG_FILE, 'w', encoding='utf-8') as f:
        config.write(f)

def load_config_values():
    config.read(CONFIG_FILE, encoding='utf-8')
    raw_paths = [p.strip() for p in config['BACKUP'].get('watch_paths', '').split(',') if p.strip()]
    return {
        'api_id': int(config['TELEGRAM'].get('api_id', 0)),
        'api_hash': config['TELEGRAM'].get('api_hash', ''),
        'phone': config['TELEGRAM'].get('phone', ''),
        'target_chat': config['TELEGRAM'].get('target_chat', 'me'),
        'is_premium': config.getboolean('TELEGRAM', 'is_premium', fallback=False),
        'watch_paths': [anonymize_path(p) for p in raw_paths],
        'settle_time': int(config['BACKUP'].get('settle_time', 5)),
        'media_store_mode': config.getboolean('BACKUP', 'media_store_mode', fallback=True)
    }

cfg = load_config_values()

MEDIA_EXTS = {
    '.jpg', '.jpeg', '.png', '.webp', '.heic', '.heif', '.raw', '.cr2', '.nef', '.arw', '.dng',
    '.mp4', '.mkv', '.mov', '.avi', '.webm', '.flv', '.wmv', '.m4v',
    '.mp3', '.flac', '.wav', '.aac', '.ogg', '.m4a'
}

# --- BASE DE DATOS SQLITE3 ---
def init_db():
    conn = sqlite3.connect(DB_FILE, check_same_thread=False)
    cursor = conn.cursor()
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS uploaded_files (
            filepath TEXT PRIMARY KEY,
            size INTEGER,
            mtime REAL,
            uploaded_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    ''')
    conn.commit()
    return conn

db_conn = init_db()
db_lock = threading.Lock()

def is_file_uploaded(filepath, size, mtime):
    anon_fp = anonymize_path(filepath)
    with db_lock:
        cursor = db_conn.cursor()
        cursor.execute('SELECT size, mtime FROM uploaded_files WHERE filepath IN (?, ?)', (anon_fp, filepath))
        row = cursor.fetchone()
        if row and row[0] == size and math.isclose(row[1], mtime, rel_tol=1e-5):
            return True
    return False

def mark_file_uploaded(filepath, size, mtime):
    anon_fp = anonymize_path(filepath)
    with db_lock:
        cursor = db_conn.cursor()
        cursor.execute('''
            INSERT OR REPLACE INTO uploaded_files (filepath, size, mtime)
            VALUES (?, ?, ?)
        ''', (anon_fp, size, mtime))
        db_conn.commit()

# --- LECTOR DE TROZOS AL VUELO ---
class FilePartReader:
    def __init__(self, filepath, offset, length, part_name):
        self.file = open(filepath, 'rb')
        self.offset = offset
        self.length = length
        self.pos = 0
        self.name = part_name
        self.file.seek(offset)

    def read(self, size=-1):
        if self.pos >= self.length:
            return b''
        if size < 0 or self.pos + size > self.length:
            size = self.length - self.pos
        data = self.file.read(size)
        self.pos += len(data)
        return data

    def seek(self, offset, whence=0):
        if whence == 0:
            self.pos = max(0, min(offset, self.length))
        elif whence == 1:
            self.pos = max(0, min(self.pos + offset, self.length))
        elif whence == 2:
            self.pos = max(0, min(self.length + offset, self.length))
        self.file.seek(self.offset + self.pos)
        return self.pos

    def tell(self):
        return self.pos

    def close(self):
        self.file.close()

# --- VARIABLES GLOBALES DE CONTROL ---
upload_queue = asyncio.Queue()
loop = asyncio.new_event_loop()
is_running = True
observer = None
app_gui = None

def log_msg(text):
    timestamp = time.strftime("%H:%M:%S")
    formatted = f"[{timestamp}] {text}"
    print(formatted)
    if app_gui:
        app_gui.append_log(formatted)

# --- LÓGICA DEL USERBOT Y COLA DE SUBIDA ---
async def upload_worker(client):
    while is_running:
        filepath = await upload_queue.get()
        try:
            real_path = resolve_path(filepath)
            if not os.path.exists(real_path) or os.path.isdir(real_path):
                continue

            await asyncio.sleep(cfg['settle_time'])
            if not os.path.exists(real_path):
                continue

            stat = os.stat(real_path)
            file_size = stat.st_size
            mtime = stat.st_mtime

            if file_size == 0 or is_file_uploaded(real_path, file_size, mtime):
                continue

            target = cfg['target_chat']
            if target != 'me':
                try:
                    target = int(target)
                except ValueError:
                    pass

            chunk_size = (3950 * 1024 * 1024) if cfg['is_premium'] else (1950 * 1024 * 1024)
            filename = os.path.basename(real_path)
            ext = os.path.splitext(filename)[1].lower()
            is_media = ext in MEDIA_EXTS
            use_force_doc = True if (cfg['media_store_mode'] or not is_media) else False
            
            # Ruta anonimizada para el caption de Telegram y los logs
            anon_path = anonymize_path(real_path)
            caption_base = f"📁 `{anon_path}`"

            log_msg(f"Subiendo: {anon_path} ({file_size / (1024*1024):.2f} MB)")

            if file_size <= chunk_size:
                await client.send_file(
                    target,
                    real_path,
                    caption=caption_base,
                    force_document=use_force_doc,
                    supports_streaming=False,
                    thumb=None
                )
            else:
                total_parts = math.ceil(file_size / chunk_size)
                for part_idx in range(total_parts):
                    offset = part_idx * chunk_size
                    length = min(chunk_size, file_size - offset)
                    part_name = f"{filename}.part{part_idx + 1:03d}"
                    
                    log_msg(f"  -> Parte {part_idx + 1}/{total_parts}: {part_name}")
                    reader = FilePartReader(real_path, offset, length, part_name)
                    try:
                        await client.send_file(
                            target,
                            reader,
                            caption=f"{caption_base}\n🧩 Parte {part_idx + 1}/{total_parts}",
                            force_document=True,
                            supports_streaming=False,
                            thumb=None,
                            file_size=length
                        )
                    finally:
                        reader.close()

            mark_file_uploaded(real_path, file_size, mtime)
            log_msg(f"Completado: {filename}")

        except Exception as e:
            log_msg(f"ERROR subiendo {os.path.basename(filepath)}: {e}")
        finally:
            upload_queue.task_done()

def initial_scan():
    log_msg("Iniciando escaneo de carpetas configuradas...")
    count = 0
    for anon_base in cfg['watch_paths']:
        real_base = resolve_path(anon_base)
        if not os.path.exists(real_base):
            log_msg(f"Aviso: La ruta no existe -> {anon_base}")
            continue
        for root, _, files in os.walk(real_base):
            for f in files:
                full_path = os.path.join(root, f)
                if f.endswith(('.tmp', '.crdownload', '.part')) or f.startswith('~$'):
                    continue
                loop.call_soon_threadsafe(upload_queue.put_nowait, full_path)
                count += 1
    log_msg(f"Escaneo finalizado. Archivos verificados en cola: {count}")

# --- MONITORIZACIÓN EN TIEMPO REAL (WATCHDOG) ---
class BackupEventHandler(FileSystemEventHandler):
    def on_created(self, event):
        if not event.is_directory:
            self._enqueue(event.src_path)

    def on_modified(self, event):
        if not event.is_directory:
            self._enqueue(event.src_path)

    def _enqueue(self, path):
        filename = os.path.basename(path)
        if filename.endswith(('.tmp', '.crdownload', '.part')) or filename.startswith('~$'):
            return
        loop.call_soon_threadsafe(upload_queue.put_nowait, path)

def restart_watchdog():
    global observer
    if observer:
        observer.stop()
        observer.join()
    observer = Observer()
    handler = BackupEventHandler()
    for anon_path in cfg['watch_paths']:
        real_path = resolve_path(anon_path)
        if os.path.exists(real_path):
            observer.schedule(handler, real_path, recursive=True)
    observer.start()
    log_msg("Monitorización en tiempo real actualizada.")

def start_telethon_loop():
    asyncio.set_event_loop(loop)
    client = TelegramClient(SESSION_FILE, cfg['api_id'], cfg['api_hash'])
    
    async def runner():
        try:
            await client.start(phone=cfg['phone'])
            log_msg("Conectado a Telegram correctamente.")
            initial_scan()
            await upload_worker(client)
        except Exception as e:
            log_msg(f"Error crítico de conexión Telegram: {e}")

    loop.run_until_complete(runner())

# --- INTERFAZ GRÁFICA (TKINTER) ---
class BackupGUI:
    def __init__(self, root):
        self.root = root
        self.root.title("Telegram Auto-Backup")
        self.root.geometry("650x460")
        self.root.minsize(550, 400)
        self.root.protocol("WM_DELETE_WINDOW", self.hide_window)

        style = ttk.Style()
        style.theme_use('clam')

        # Frame Superior: Rutas configuradas
        top_frame = ttk.LabelFrame(root, text=" Discos / Carpetas Monitorizadas ", padding=10)
        top_frame.pack(fill="x", padx=12, pady=(10, 5))

        self.paths_listbox = tk.Listbox(top_frame, height=5, font=("Segoe UI", 9), bg="#f9f9f9", relief="flat", borderwidth=1)
        self.paths_listbox.pack(side="left", fill="both", expand=True)

        scrollbar_paths = ttk.Scrollbar(top_frame, orient="vertical", command=self.paths_listbox.yview)
        scrollbar_paths.pack(side="right", fill="y")
        self.paths_listbox.config(yscrollcommand=scrollbar_paths.set)

        # Frame Central: Botones de acción
        btn_frame = ttk.Frame(root, padding=(12, 5))
        btn_frame.pack(fill="x")

        self.btn_options = ttk.Button(btn_frame, text="⚙ Opciones y Rutas", command=self.open_options)
        self.btn_options.pack(side="left", padx=(0, 8))

        self.btn_rescan = ttk.Button(btn_frame, text="🔄 Forzar Re-escaneo", command=lambda: threading.Thread(target=initial_scan, daemon=True).start())
        self.btn_rescan.pack(side="left", padx=(0, 8))

        self.btn_hide = ttk.Button(btn_frame, text="🗕 Minimizar al Tray", command=self.hide_window)
        self.btn_hide.pack(side="right")

        # Frame Inferior: Log de actividad
        log_frame = ttk.LabelFrame(root, text=" Registro de Actividad ", padding=10)
        log_frame.pack(fill="both", expand=True, padx=12, pady=(5, 12))

        self.log_text = tk.Text(log_frame, state="disabled", font=("Consolas", 8), bg="#1e1e1e", fg="#d4d4d4", wrap="word")
        self.log_text.pack(side="left", fill="both", expand=True)

        scrollbar_log = ttk.Scrollbar(log_frame, orient="vertical", command=self.log_text.yview)
        scrollbar_log.pack(side="right", fill="y")
        self.log_text.config(yscrollcommand=scrollbar_log.set)

        self.refresh_paths_list()

    def refresh_paths_list(self):
        self.paths_listbox.delete(0, tk.END)
        if not cfg['watch_paths']:
            self.paths_listbox.insert(tk.END, "  (No hay carpetas configuradas. Pulsa 'Opciones y Rutas' para añadir)")
        else:
            for p in cfg['watch_paths']:
                real_p = resolve_path(p)
                status = "✔" if os.path.exists(real_p) else "❌ (No encontrada)"
                self.paths_listbox.insert(tk.END, f"  {status}  {p}")

    def append_log(self, msg):
        def _insert():
            self.log_text.config(state="normal")
            self.log_text.insert(tk.END, msg + "\n")
            self.log_text.see(tk.END)
            self.log_text.config(state="disabled")
        self.root.after(0, _insert)

    def hide_window(self):
        self.root.withdraw()

    def show_window(self):
        self.root.deiconify()
        self.root.lift()
        self.root.focus_force()

    def open_options(self):
        OptionsWindow(self.root, self)

# --- VENTANA DE OPCIONES ---
class OptionsWindow(tk.Toplevel):
    def __init__(self, parent, main_gui):
        super().__init__(parent)
        self.main_gui = main_gui
        self.title("Opciones de Telegram Auto-Backup")
        self.geometry("540x480")
        self.resizable(False, False)
        self.grab_set()

        notebook = ttk.Notebook(self)
        notebook.pack(fill="both", expand=True, padx=10, pady=10)

        # Pestaña 1: Carpetas y Backup
        tab_backup = ttk.Frame(notebook, padding=10)
        notebook.add(tab_backup, text="Carpetas y Backup")

        ttk.Label(tab_backup, text="Rutas vigiladas (carpeta de usuario anonimizada como ~):", font=("Segoe UI", 9, "bold")).pack(anchor="w")
        
        list_frame = ttk.Frame(tab_backup)
        list_frame.pack(fill="both", expand=True, pady=5)

        self.opt_listbox = tk.Listbox(list_frame, height=7, font=("Segoe UI", 9))
        self.opt_listbox.pack(side="left", fill="both", expand=True)
        for p in cfg['watch_paths']:
            self.opt_listbox.insert(tk.END, anonymize_path(p))

        btn_col = ttk.Frame(list_frame)
        btn_col.pack(side="right", fill="y", padx=(5, 0))
        ttk.Button(btn_col, text="+ Añadir Carpeta", command=self.add_folder).pack(fill="x", pady=(0, 5))
        ttk.Button(btn_col, text="- Quitar Seleccionada", command=self.remove_folder).pack(fill="x")

        # Ajustes adicionales de backup
        settings_grid = ttk.Frame(tab_backup)
        settings_grid.pack(fill="x", pady=10)

        ttk.Label(settings_grid, text="Tiempo de espera tras detectar archivo (seg):").grid(row=0, column=0, sticky="w", pady=4)
        self.settle_var = tk.StringVar(value=str(cfg['settle_time']))
        ttk.Entry(settings_grid, textvariable=self.settle_var, width=10).grid(row=0, column=1, sticky="w", padx=10)

        self.store_var = tk.BooleanVar(value=cfg['media_store_mode'])
        ttk.Checkbutton(settings_grid, text="Modo Store (subir multimedia original sin compresión)", variable=self.store_var).grid(row=1, column=0, columnspan=2, sticky="w", pady=4)

        self.premium_var = tk.BooleanVar(value=cfg['is_premium'])
        ttk.Checkbutton(settings_grid, text="Cuenta Telegram Premium (límite 4 GB por parte en vez de 2 GB)", variable=self.premium_var).grid(row=2, column=0, columnspan=2, sticky="w", pady=4)

        # Pestaña 2: Credenciales Telegram
        tab_tg = ttk.Frame(notebook, padding=15)
        notebook.add(tab_tg, text="Cuenta Telegram")

        ttk.Label(tab_tg, text="API ID:").grid(row=0, column=0, sticky="w", pady=6)
        self.api_id_var = tk.StringVar(value=str(cfg['api_id']))
        ttk.Entry(tab_tg, textvariable=self.api_id_var, width=35).grid(row=0, column=1, sticky="w", padx=10)

        ttk.Label(tab_tg, text="API Hash:").grid(row=1, column=0, sticky="w", pady=6)
        self.api_hash_var = tk.StringVar(value=cfg['api_hash'])
        ttk.Entry(tab_tg, textvariable=self.api_hash_var, width=35).grid(row=1, column=1, sticky="w", padx=10)

        ttk.Label(tab_tg, text="Teléfono (+34...):").grid(row=2, column=0, sticky="w", pady=6)
        self.phone_var = tk.StringVar(value=cfg['phone'])
        ttk.Entry(tab_tg, textvariable=self.phone_var, width=35).grid(row=2, column=1, sticky="w", padx=10)

        ttk.Label(tab_tg, text="Chat Destino ('me' o ID):").grid(row=3, column=0, sticky="w", pady=6)
        self.target_var = tk.StringVar(value=str(cfg['target_chat']))
        ttk.Entry(tab_tg, textvariable=self.target_var, width=35).grid(row=3, column=1, sticky="w", padx=10)

        ttk.Label(tab_tg, text="* Nota: Si cambias API ID, Hash o Teléfono, reinicia la aplicación.", foreground="#666666", font=("Segoe UI", 8)).grid(row=4, column=0, columnspan=2, sticky="w", pady=15)

        # Botones Guardar / Cancelar
        bottom_frame = ttk.Frame(self, padding=(10, 0, 10, 10))
        bottom_frame.pack(fill="x")
        ttk.Button(bottom_frame, text="Guardar y Aplicar", command=self.save_settings).pack(side="right", padx=(5, 0))
        ttk.Button(bottom_frame, text="Cancelar", command=self.destroy).pack(side="right")

    def add_folder(self):
        folder = filedialog.askdirectory(title="Selecciona disco o carpeta para backup")
        if folder:
            anon_folder = anonymize_path(folder)
            existing = self.opt_listbox.get(0, tk.END)
            if anon_folder not in existing:
                self.opt_listbox.insert(tk.END, anon_folder)

    def remove_folder(self):
        sel = self.opt_listbox.curselection()
        if sel:
            self.opt_listbox.delete(sel[0])

    def save_settings(self):
        global cfg
        try:
            settle = int(self.settle_var.get())
            api_id = int(self.api_id_var.get())
        except ValueError:
            messagebox.showerror("Error", "API ID y Tiempo de espera deben ser números enteros.", parent=self)
            return

        paths = [anonymize_path(p) for p in self.opt_listbox.get(0, tk.END)]
        
        config['TELEGRAM']['api_id'] = str(api_id)
        config['TELEGRAM']['api_hash'] = self.api_hash_var.get().strip()
        config['TELEGRAM']['phone'] = self.phone_var.get().strip()
        config['TELEGRAM']['target_chat'] = self.target_var.get().strip()
        config['TELEGRAM']['is_premium'] = str(self.premium_var.get()).lower()

        config['BACKUP']['watch_paths'] = ', '.join(paths)
        config['BACKUP']['settle_time'] = str(settle)
        config['BACKUP']['media_store_mode'] = str(self.store_var.get()).lower()

        with open(CONFIG_FILE, 'w', encoding='utf-8') as f:
            config.write(f)

        cfg = load_config_values()
        self.main_gui.refresh_paths_list()
        restart_watchdog()
        log_msg("Configuración guardada y aplicada.")
        threading.Thread(target=initial_scan, daemon=True).start()
        self.destroy()

# --- SYSTEM TRAY (BANDEJA DE WINDOWS) ---
def create_tray_icon():
    image = Image.new('RGB', (64, 64), color=(36, 161, 222))
    draw = ImageDraw.Draw(image)
    draw.polygon([(16, 32), (48, 16), (40, 48), (30, 36)], fill=(255, 255, 255))
    return image

def run_tray():
    def on_open(icon, item):
        if app_gui:
            app_gui.root.after(0, app_gui.show_window)

    def on_rescan(icon, item):
        threading.Thread(target=initial_scan, daemon=True).start()

    def on_quit(icon, item):
        global is_running
        is_running = False
        icon.stop()
        os._exit(0)

    menu = pystray.Menu(
        pystray.MenuItem('Abrir Panel', on_open, default=True),
        pystray.MenuItem('Forzar re-escaneo ahora', on_rescan),
        pystray.MenuSeparator(),
        pystray.MenuItem('Salir', on_quit)
    )
    icon = pystray.Icon("TGBackup", create_tray_icon(), "Telegram Auto-Backup", menu)
    icon.run()

def main():
    global app_gui
    root = tk.Tk()
    app_gui = BackupGUI(root)

    tg_thread = threading.Thread(target=start_telethon_loop, daemon=True)
    tg_thread.start()

    restart_watchdog()

    tray_thread = threading.Thread(target=run_tray, daemon=True)
    tray_thread.start()

    root.mainloop()

if __name__ == '__main__':
    main()
