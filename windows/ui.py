import customtkinter as ctk

ctk.set_appearance_mode("light")
ctk.set_default_color_theme("blue")

BG = "#F4F7FB"
CARD = "#FFFFFF"
LINE = "#E2E8F0"
INK = "#0F172A"
MUTED = "#64748B"
FAINT = "#94A3B8"
CHIP = "#E8EDF4"
ACCENT = "#0F9D8A"
ACCENT_SOFT = "#E1F5F2"
VIOLET = "#6D5BD0"
GREEN = "#16A34A"
DANGER = "#E11D48"
AMBER = "#D99A00"

ICON_FONT = "Segoe MDL2 Assets"
ICONS = {
    "phone": "\uE717", "hangup": "\uE778", "chat": "\uE8BD", "contact": "\uE77B",
    "people": "\uE716", "history": "\uE81C", "edit": "\uE70F", "settings": "\uE713",
    "back": "\uE72B", "mic": "\uE720", "send": "\uE724", "attach": "\uE723",
    "video": "\uE714", "delete": "\uE74D", "search": "\uE721", "lock": "\uE72E",
    "copy": "\uE8C8", "close": "\uE711", "check": "\uE73E", "download": "\uE896",
    "volume": "\uE767", "pause": "\uE769", "play": "\uE768", "stop": "\uE71A",
    "add": "\uE710", "more": "\uE712", "folder": "\uE8B7", "save": "\uE74E",
    "reply": "\uE7A7", "photo": "\uE91B", "doc": "\uE8A5", "personadd": "\uE8FA",
    "block": "\uE733", "home": "\uE80F",
}

_PALETTE = ["#0F9D8A", "#2563EB", "#7C3AED", "#EA580C", "#0891B2", "#BE185D", "#CA8A04", "#475569"]


def font(size=14, bold=False, italic=False):
    return ctk.CTkFont(size=size, weight="bold" if bold else "normal", slant="italic" if italic else "roman")


def ifont(size=18):
    return ctk.CTkFont(family=ICON_FONT, size=size)


def card(parent, **kw):
    return ctk.CTkFrame(parent, fg_color=CARD, corner_radius=20, border_width=1, border_color=LINE, **kw)


def tile(parent, what, color, size=44, icon=True):
    f = ctk.CTkFrame(parent, width=size, height=size, corner_radius=int(size * 0.3), fg_color=color)
    f.pack_propagate(False)
    if icon:
        lbl = ctk.CTkLabel(f, text=ICONS[what], font=ifont(int(size * 0.46)), text_color="white")
    else:
        lbl = ctk.CTkLabel(f, text=what, font=font(int(size * 0.38), True), text_color="white")
    lbl.place(relx=0.5, rely=0.5, anchor="center")
    return f


def icon_button(parent, name, command, size=40, fg=ACCENT, color="white", hover=None):
    return ctk.CTkButton(
        parent, text=ICONS[name], font=ifont(int(size * 0.45)), width=size, height=size,
        corner_radius=size // 2, fg_color=fg, text_color=color, hover_color=hover or fg, command=command)


def pill(parent, text, command, fg=ACCENT, color="white", **kw):
    return ctk.CTkButton(parent, text=text, command=command, fg_color=fg, text_color=color,
                         hover_color=fg, corner_radius=14, height=38, font=font(14, True), **kw)


def avatar(parent, name, size=44, group=False):
    ch = "\uE716" if group else ((name or "?")[:1] or "?")
    color = _PALETTE[sum(ord(c) for c in (name or "?")) % len(_PALETTE)]
    return ctk.CTkLabel(parent, text=ch, width=size, height=size, corner_radius=size // 2,
                        fg_color=color, text_color="white",
                        font=ifont(int(size * 0.45)) if group else font(int(size * 0.4), True))


def entry(parent, placeholder="", show=None, **kw):
    return ctk.CTkEntry(parent, placeholder_text=placeholder, show=show, fg_color="white",
                        border_color=LINE, text_color=INK, height=40, corner_radius=12, **kw)


def label(parent, text, size=14, bold=False, color=INK, **kw):
    return ctk.CTkLabel(parent, text=text, font=font(size, bold), text_color=color, **kw)


def bind_tree(w, seq, fn):
    try:
        w.bind(seq, fn, add="+")
    except Exception:
        pass
    for c in w.winfo_children():
        bind_tree(c, seq, fn)


def _cursor(w):
    try:
        w.configure(cursor="hand2")
    except Exception:
        pass
    for c in w.winfo_children():
        _cursor(c)


def clickable(w, cmd):
    bind_tree(w, "<Button-1>", lambda e: cmd())
    _cursor(w)
