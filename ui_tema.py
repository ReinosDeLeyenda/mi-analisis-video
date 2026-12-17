import tkinter as tk
from tkinter import ttk

PALETA_OSCURA = {
    "bg": "#1e1e1e",
    "panel": "#252526",
    "input": "#333333",
    "fg": "#e0e0e0",
    "fg_muted": "#a0a0a0",
    "sel": "#094771",
    "border": "#3c3c3c",
    "accent": "#0e639c"
}

PALETA_CLARA = {
    "bg": "#f0f0f0",
    "panel": "#ffffff",
    "input": "#ffffff",
    "fg": "#111111",
    "fg_muted": "#555555",
    "sel": "#0078d7",
    "border": "#cccccc",
    "accent": "#0078d7"
}

def obtener_paleta(oscuro):
    return PALETA_OSCURA if oscuro else PALETA_CLARA

def aplicar_tema(app):
    oscuro = bool(app.var_modo_oscuro.get())
    pal = obtener_paleta(oscuro)
    style = ttk.Style(app.root)

    try:
        style.theme_use("clam")
    except Exception:
        pass

    app.root.configure(bg=pal["bg"])

    style.configure(".", background=pal["bg"], foreground=pal["fg"], fieldbackground=pal["input"], bordercolor=pal["border"], troughcolor=pal["panel"], insertcolor=pal["fg"])
    style.configure("TFrame", background=pal["bg"])
    style.configure("TLabelframe", background=pal["bg"], foreground=pal["fg"], bordercolor=pal["border"])
    style.configure("TLabelframe.Label", background=pal["bg"], foreground=pal["fg"], font=("Segoe UI", 9, "bold"))
    style.configure("TLabel", background=pal["bg"], foreground=pal["fg"])
    style.configure("TCheckbutton", background=pal["bg"], foreground=pal["fg"])
    style.map("TCheckbutton", background=[("active", pal["bg"])])

    style.configure("TButton", background=pal["input"], foreground=pal["fg"], bordercolor=pal["border"], padding=4)
    style.map("TButton", background=[("active", pal["sel"]), ("pressed", pal["accent"])], foreground=[("active", "#ffffff")])

    style.configure("TCombobox", fieldbackground=pal["input"], background=pal["input"], foreground=pal["fg"], arrowcolor=pal["fg"])
    style.map("TCombobox", fieldbackground=[("readonly", pal["input"])], selectbackground=[("readonly", pal["sel"])], selectforeground=[("readonly", "#ffffff")])

    style.configure("Treeview", background=pal["panel"], foreground=pal["fg"], fieldbackground=pal["panel"], bordercolor=pal["border"], rowheight=22)
    style.configure("Treeview.Heading", background=pal["input"], foreground=pal["fg"], bordercolor=pal["border"], font=("Segoe UI", 9, "bold"))
    style.map("Treeview", background=[("selected", pal["sel"])], foreground=[("selected", "#ffffff")])
    style.map("Treeview.Heading", background=[("active", pal["sel"])], foreground=[("active", "#ffffff")])

    style.configure("TNotebook", background=pal["bg"], bordercolor=pal["border"])
    style.configure("TNotebook.Tab", background=pal["input"], foreground=pal["fg"], padding=[10, 4])
    style.map("TNotebook.Tab", background=[("selected", pal["sel"])], foreground=[("selected", "#ffffff")])

    style.configure("Horizontal.TProgressbar", background=pal["accent"], troughcolor=pal["input"], bordercolor=pal["border"])

    if hasattr(app, "listbox_rutas"): app.list_rutas = app.listbox_rutas
    if hasattr(app, "list_rutas"):
        app.list_rutas.configure(bg=pal["panel"], fg=pal["fg"], selectbackground=pal["sel"], selectforeground="#ffffff", highlightbackground=pal["border"])


    if hasattr(app, "tree"):
        if oscuro:
            app.tree.tag_configure("recortable", background="#4a2c00", foreground="#ffb74d")
            app.tree.tag_configure("revisar", background="#423800", foreground="#fff176")
            app.tree.tag_configure("critico", background="#4d1414", foreground="#ff8a80")
        else:
            app.tree.tag_configure("recortable", background="#ffe0b2", foreground="#b34700")
            app.tree.tag_configure("revisar", background="#fff9c4", foreground="#7a6200")
            app.tree.tag_configure("critico", background="#ffcdd2", foreground="#990000")
    if hasattr(app, "btn_tema"):
        app.btn_tema.configure(text="☀️ Modo Claro" if oscuro else "🌙 Modo Oscuro")
