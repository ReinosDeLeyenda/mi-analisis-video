import threading

try:
    import pystray
    from PIL import Image, ImageDraw
    HAS_TRAY = True
except ImportError:
    HAS_TRAY = False

def _crear_icono_imagen():
    img = Image.new("RGBA", (64, 64), (30, 115, 190, 255))
    draw = ImageDraw.Draw(img)
    draw.rounded_rectangle((4, 4, 60, 60), radius=12, fill=(30, 115, 190, 255), outline=(255, 255, 255, 255), width=3)
    draw.polygon([(24, 18), (24, 46), (48, 32)], fill=(255, 255, 255, 255))
    return img

def minimizar_a_tray(app):
    if not HAS_TRAY:
        app.root.iconify()
        return

    if getattr(app, "tray_icon", None) is not None:
        app.root.withdraw()
        return

    app.root.withdraw()

    def _restaurar(icon=None, item=None):
        if getattr(app, "tray_icon", None):
            try:
                app.tray_icon.stop()
            except Exception:
                pass
            app.tray_icon = None
        app.root.after(0, lambda: (app.root.deiconify(), app.root.lift(), app.root.focus_force()))

    def _salir(icon=None, item=None):
        if getattr(app, "tray_icon", None):
            try:
                app.tray_icon.stop()
            except Exception:
                pass
            app.tray_icon = None
        app.root.after(0, app.al_cerrar_ventana)

    menu = pystray.Menu(
        pystray.MenuItem("Restaurar Auditor de Videos", _restaurar, default=True),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("Salir completamente", _salir)
    )

    app.tray_icon = pystray.Icon("AuditorVideos", _crear_icono_imagen(), "Auditor de Vídeos Corruptos", menu)
    threading.Thread(target=app.tray_icon.run, daemon=True).start()
