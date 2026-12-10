import base64
import io
import os
import threading
import time
import tkinter as tk
import zipfile
from tkinter import filedialog

import customtkinter as ctk
import requests
from PIL import Image

import sounds
import store
import ui as U
from chat import Chat, fmt_dur, fmt_size, preview
from engine import Engine
from voice import VoiceRec


# ====================== कॉल की खिड़की ======================
class CallWindow(ctk.CTkToplevel):
    def __init__(self, app, engine):
        super().__init__(app)
        self.engine = engine
        self.mode = ""
        self.title("कॉल")
        self.geometry("380x720")
        self.configure(fg_color=U.BG)
        self.attributes("-topmost", True)
        self.protocol("WM_DELETE_WINDOW", lambda: None)

        self.avatar = U.avatar(self, "?", 100)
        self.avatar.pack(pady=(30, 10))
        self.name = U.label(self, "", 24, True)
        self.name.pack()
        self.sub = U.label(self, "", 13, False, U.MUTED)
        self.sub.pack()
        self.status = U.label(self, "", 15, False, U.ACCENT)
        self.status.pack(pady=(8, 2))
        self.notice = U.label(self, "", 13, False, U.AMBER, wraplength=330, justify="center")
        self.notice.pack(pady=2)

        self.ring_f = ctk.CTkFrame(self, fg_color="transparent")
        U.icon_button(self.ring_f, "hangup", self._decline, 70, U.DANGER).pack(side="left", padx=26)
        U.icon_button(self.ring_f, "phone", engine.answer, 70, U.GREEN).pack(side="left", padx=26)

        self.act_f = ctk.CTkFrame(self, fg_color="transparent")
        row1 = ctk.CTkFrame(self.act_f, fg_color="transparent")
        row1.pack(pady=4)
        self.b_mute = ctk.CTkButton(row1, text="म्यूट", width=100, command=lambda: self._tap(engine.toggle_mute))
        self.b_mute.pack(side="left", padx=4)
        self.b_hold = ctk.CTkButton(row1, text="होल्ड", width=100, command=lambda: self._tap(engine.toggle_hold))
        self.b_hold.pack(side="left", padx=4)
        self.b_rec = ctk.CTkButton(row1, text="रिकॉर्ड", width=100, command=lambda: self._tap(engine.toggle_record))
        self.b_rec.pack(side="left", padx=4)
        row2 = ctk.CTkFrame(self.act_f, fg_color="transparent")
        row2.pack(pady=4)
        ctk.CTkButton(row2, text="कीपैड", width=100, fg_color=U.CHIP, text_color=U.INK, hover_color="#D5DCE8",
                      command=self._toggle_pad).pack(side="left", padx=4)
        ctk.CTkButton(row2, text="नोट", width=100, fg_color=U.CHIP, text_color=U.INK, hover_color="#D5DCE8",
                      command=self._toggle_note).pack(side="left", padx=4)
        self.pad_f = ctk.CTkFrame(self.act_f, fg_color="transparent")
        for i, k in enumerate("123456789*0#"):
            ctk.CTkButton(self.pad_f, text=k, width=56, height=44, fg_color=U.CHIP, text_color=U.INK,
                          hover_color="#D5DCE8", command=lambda c=k: self._digit(c)).grid(
                row=i // 3, column=i % 3, padx=3, pady=3)
        self.note_box = ctk.CTkTextbox(self.act_f, width=320, height=80, fg_color="white",
                                       text_color=U.INK, border_width=1, border_color=U.LINE)
        self.note_box.bind("<KeyRelease>", lambda e: setattr(engine.st, "note", self.note_box.get("1.0", "end")))
        self.pad_on = False
        self.note_on = False

        self.hang = U.icon_button(self, "hangup", engine.hangup, 70, U.DANGER)
        self.hang.pack(side="bottom", pady=24)

    def _tap(self, fn):
        sounds.play("tap")
        fn()

    def _digit(self, c):
        sounds.dtmf(c)
        self.engine.send_digit(c)

    def _decline(self):
        if self.engine.st.phase == "incoming":
            self.engine.decline()
        else:
            self.engine.hangup()

    def _toggle_pad(self):
        sounds.play("tap")
        self.pad_on = not self.pad_on
        if self.pad_on:
            self.pad_f.pack(pady=6)
        else:
            self.pad_f.pack_forget()

    def _toggle_note(self):
        sounds.play("tap")
        self.note_on = not self.note_on
        if self.note_on:
            self.note_box.pack(pady=6)
        else:
            self.note_box.pack_forget()

    def update_view(self):
        st = self.engine.st
        label = st.peer_name or st.peer_id
        self.avatar.configure(text=(label[:1] or "?"))
        self.name.configure(text=label)
        self.sub.configure(text=st.peer_id if st.peer_name else "")

        secs = int(time.time() - st.started) if st.started else 0
        timer = f"{secs // 60:02d}:{secs % 60:02d}"
        ringing_owner = st.ai and st.owner_ringing
        if st.phase == "outgoing":
            text = "कॉल लगाई जा रही है…"
        elif st.phase == "incoming":
            text = "आपको कॉल आ रही है"
        elif st.phase == "connecting":
            text = "कनेक्ट हो रहा है…"
        elif ringing_owner:
            text = "कोड सही — लाइन पर है"
        elif st.phase == "active" and st.ai:
            text = f"AI असिस्टेंट बात कर रहा है • {timer}"
        else:
            text = timer
        self.status.configure(text=text)

        notes = []
        if st.info:
            notes.append(st.info)
        if st.remote_hold:
            notes.append("⏸ सामने वाले ने आपको होल्ड पर रखा है")
        if st.hold:
            notes.append("⏸ आपने कॉल होल्ड पर रखी है")
        if st.recording:
            notes.append("● रिकॉर्डिंग चालू")
        if st.remote_recording:
            notes.append("● सामने वाला कॉल रिकॉर्ड कर रहा है")
        self.notice.configure(text="\n".join(notes))

        if st.phase == "incoming" or ringing_owner:
            mode = "ring"
        elif st.phase == "active" and not st.ai:
            mode = "active"
        else:
            mode = "end"
        if mode != self.mode:
            self.mode = mode
            self.ring_f.pack_forget()
            self.act_f.pack_forget()
            self.hang.pack_forget()
            if mode == "ring":
                self.ring_f.pack(pady=40)
                self.lift()
                self.attributes("-topmost", True)
            elif mode == "active":
                self.act_f.pack(pady=10)
                self.hang.pack(side="bottom", pady=24)
            else:
                self.hang.pack(side="bottom", pady=24)

        if mode == "active":
            self.b_mute.configure(fg_color=U.ACCENT if st.muted else U.CHIP,
                                  text_color="white" if st.muted else U.INK, hover_color=U.ACCENT)
            self.b_hold.configure(fg_color=U.AMBER if st.hold else U.CHIP,
                                  text_color="white" if st.hold else U.INK, hover_color=U.AMBER)
            self.b_rec.configure(fg_color=U.DANGER if st.recording else U.CHIP,
                                 text_color="white" if st.recording else U.INK, hover_color=U.DANGER)


# ====================== चैट की खिड़की ======================
class ChatWindow(ctk.CTkToplevel):
    def __init__(self, app, peer):
        super().__init__(app)
        self.app = app
        self.peer = peer
        self.chat = app.chat
        self.me = app.cfg["my_id"]
        self.group = peer.startswith("g:")
        self.imgs = {}
        self.sig = None
        self.status = ""
        self.status_until = 0.0
        self.reply = None
        self.editing = None
        self.voice = None

        self.geometry("500x780")
        self.configure(fg_color=U.BG)
        self.title(f"चैट • {self.chat.title(peer)}")

        head = ctk.CTkFrame(self, fg_color=U.CARD, corner_radius=0)
        head.pack(fill="x")
        self.avatar = U.avatar(head, self.chat.title(peer), 42, self.group)
        self.avatar.pack(side="left", padx=12, pady=10)
        col = ctk.CTkFrame(head, fg_color="transparent")
        col.pack(side="left")
        self.title_lbl = U.label(col, self.chat.title(peer), 16, True)
        self.title_lbl.pack(anchor="w")
        self.sub_lbl = U.label(col, "", 11, False, U.MUTED)
        self.sub_lbl.pack(anchor="w")
        U.icon_button(head, "more", self.more_menu, 36, U.CHIP, U.INK, "#D5DCE8").pack(side="right", padx=(4, 12))
        if not self.group:
            U.icon_button(head, "phone", self.call, 36, U.GREEN).pack(side="right", padx=4)
            U.icon_button(head, "video", self.video, 36, U.VIOLET).pack(side="right", padx=4)

        self.body = ctk.CTkScrollableFrame(self, fg_color="transparent")
        self.body.pack(fill="both", expand=True, padx=6, pady=6)

        self.up_lbl = U.label(self, "", 12, False, U.ACCENT)
        self.up_lbl.pack(fill="x", padx=12)

        self.banner = ctk.CTkFrame(self, fg_color=U.ACCENT_SOFT, corner_radius=12)
        self.banner_lbl = U.label(self.banner, "", 12, False, U.INK, anchor="w", justify="left", wraplength=380)
        self.banner_lbl.pack(side="left", padx=10, pady=6, fill="x", expand=True)
        U.icon_button(self.banner, "close", self.clear_banner, 26, U.ACCENT_SOFT, U.INK, "#CFEDE8").pack(
            side="right", padx=6)

        self.bar = ctk.CTkFrame(self, fg_color=U.CARD, corner_radius=0)
        self.bar.pack(fill="x", side="bottom")
        U.icon_button(self.bar, "attach", self.attach_menu, 38, U.CHIP, U.ACCENT, "#D5DCE8").pack(
            side="left", padx=(8, 2), pady=8)
        self.entry = U.entry(self.bar, "मैसेज लिखिए")
        self.entry.pack(side="left", fill="x", expand=True, padx=4, pady=8)
        self.entry.bind("<Return>", self.send)
        self.mic_btn = U.icon_button(self.bar, "mic", self.toggle_voice, 38, U.CHIP, U.ACCENT, "#D5DCE8")
        self.mic_btn.pack(side="left", padx=2)
        U.icon_button(self.bar, "send", self.send, 38, U.ACCENT).pack(side="left", padx=(2, 8))

        self.chat.active_peer = peer
        self.chat.mark_read(peer)
        self.protocol("WM_DELETE_WINDOW", self.close)
        self.after(150, self.lift)
        self.after(300, self.refresh)

    # ---------- basics ----------
    def close(self):
        if self.voice:
            self.voice.cancel()
        if self.chat.active_peer == self.peer:
            self.chat.active_peer = ""
        self.app.chat_wins.pop(self.peer, None)
        self.destroy()

    def say(self, text, secs=5):
        self.status = text
        self.status_until = time.time() + secs

    def call(self):
        sounds.play("tap")
        self.app.engine.dial(self.peer)

    def video(self):
        self.say("वीडियो कॉल अगले अपडेट में आ रही है", 4)

    def more_menu(self):
        m = tk.Menu(self, tearoff=0)
        if self.group:
            m.add_command(label="सदस्य देखो", command=self.show_members)
            m.add_command(label="सदस्य जोड़ो", command=self.add_member)
            m.add_command(label="ग्रुप छोड़ो", command=self.leave)
        else:
            m.add_command(label="कॉन्टैक्ट का नाम", command=self.rename)
            blocked = self.peer in store.blocked()
            m.add_command(label="अनब्लॉक" if blocked else "ब्लॉक करो", command=self.toggle_block)
        x = self.winfo_pointerx()
        y = self.winfo_pointery()
        m.tk_popup(x, y)

    def show_members(self):
        names = [store.contacts().get(x) or x for x in self.chat.members(self.peer)]
        self.say("सदस्य: " + ", ".join(names), 12)

    def add_member(self):
        v = ctk.CTkInputDialog(text="सदस्य की ID:", title="सदस्य जोड़ो").get_input()
        if v:
            v = "".join(c for c in v if c.isdigit())
            if len(v) >= 4:
                self.chat.add_member(self.peer, v)

    def leave(self):
        self.chat.leave_group(self.peer)
        self.close()

    def rename(self):
        v = ctk.CTkInputDialog(text="नाम:", title="कॉन्टैक्ट का नाम").get_input()
        if v is not None:
            store.set_contact(self.peer, v)
            self.chat.version += 1

    def toggle_block(self):
        store.set_blocked(self.peer, self.peer not in store.blocked())

    # ---------- send ----------
    def show_banner(self, text):
        self.banner_lbl.configure(text=text)
        self.banner.pack(fill="x", padx=10, pady=(0, 4), before=self.bar)

    def clear_banner(self):
        if self.editing:
            self.entry.delete(0, "end")
        self.reply = None
        self.editing = None
        self.banner.pack_forget()

    def send(self, event=None):
        t = self.entry.get().strip()
        if not t:
            return
        if self.editing:
            self.chat.edit(self.editing, t)
        else:
            q = ""
            if self.reply:
                who = "आप" if self.reply["from"] == self.me else (
                    store.contacts().get(self.reply["from"]) or self.reply["fromName"] or self.reply["from"])
                q = f"{who}: {preview(self.reply)[:80]}"
            self.chat.send_text(self.peer, t, q)
        self.entry.delete(0, "end")
        self.reply = None
        self.editing = None
        self.banner.pack_forget()

    def attach_menu(self):
        m = tk.Menu(self, tearoff=0)
        m.add_command(label="फ़ोटो", command=lambda: self.attach("image"))
        m.add_command(label="वीडियो (8 MB तक)", command=lambda: self.attach("video"))
        m.add_command(label="फ़ाइल (8 MB तक)", command=lambda: self.attach("file"))
        m.tk_popup(self.winfo_pointerx(), self.winfo_pointery())

    def attach(self, kind):
        types = {
            "image": [("फ़ोटो", "*.jpg *.jpeg *.png *.bmp *.gif *.webp"), ("सभी", "*.*")],
            "video": [("वीडियो", "*.mp4 *.mkv *.mov *.avi *.3gp *.webm"), ("सभी", "*.*")],
            "file": [("सभी फ़ाइलें", "*.*")],
        }[kind]
        p = filedialog.askopenfilename(parent=self, filetypes=types)
        if p:
            self.chat.send_path(self.peer, p, kind)

    def toggle_voice(self):
        if self.voice is None:
            if self.app.engine.st.phase != "idle":
                self.say("कॉल के दौरान वॉइस मैसेज नहीं भेज सकते", 4)
                return
            try:
                v = VoiceRec()
                v.start()
                self.voice = v
                self.mic_btn.configure(fg_color=U.DANGER, text_color="white", hover_color=U.DANGER)
            except Exception as e:
                self.say(f"⚠️ माइक शुरू नहीं हुआ: {e}", 6)
        else:
            v = self.voice
            self.voice = None
            self.mic_btn.configure(fg_color=U.CHIP, text_color=U.ACCENT, hover_color="#D5DCE8")
            r = v.stop()
            if r is None:
                self.say("बहुत छोटा रिकॉर्ड, भेजा नहीं", 4)
            else:
                self.chat.send_voice(self.peer, r[0], r[1])

    # ---------- media ----------
    def open_media(self, m):
        self.say("⬇ डाउनलोड हो रहा है…", 60)

        def run():
            try:
                f = self.chat.fetch_file(m)
                sounds.play("download_done")
                self.status = ""
                os.startfile(str(f))
            except Exception as e:
                sounds.play("error")
                self.say(f"⚠️ {e}", 8)

        threading.Thread(target=run, daemon=True).start()

    def thumb_image(self, m):
        if m["id"] in self.imgs:
            return self.imgs[m["id"]]
        b64 = self.chat.thumb(m)
        if not b64:
            return None
        try:
            im = Image.open(io.BytesIO(base64.b64decode(b64))).convert("RGB")
            img = ctk.CTkImage(light_image=im, dark_image=im, size=im.size)
            self.imgs[m["id"]] = img
            return img
        except Exception:
            return None

    # ---------- bubbles ----------
    def msg_menu(self, e, m):
        mine = m["from"] == self.me
        menu = tk.Menu(self, tearoff=0)
        if not m["deleted"]:
            menu.add_command(label="जवाब दो", command=lambda: self.set_reply(m))
            if m["type"] == "text":
                menu.add_command(label="कॉपी", command=lambda: self.copy(m))
            if mine and m["type"] == "text":
                menu.add_command(label="संपादित करो", command=lambda: self.set_edit(m))
            if mine:
                menu.add_command(label="सबके लिए हटाओ", command=lambda: self.chat.delete_all(m))
        menu.add_command(label="सिर्फ़ मेरे लिए हटाओ", command=lambda: self.chat.delete_me(m))
        menu.tk_popup(e.x_root, e.y_root)

    def set_reply(self, m):
        self.editing = None
        self.reply = m
        who = "आप" if m["from"] == self.me else (store.contacts().get(m["from"]) or m["fromName"] or m["from"])
        self.show_banner(f"जवाब: {who}: {preview(m)[:80]}")
        self.entry.focus()

    def set_edit(self, m):
        self.reply = None
        self.editing = m
        self.entry.delete(0, "end")
        self.entry.insert(0, m["text"])
        self.show_banner("संपादित कर रहे हैं")
        self.entry.focus()

    def copy(self, m):
        self.clipboard_clear()
        self.clipboard_append(m["text"])
        self.say("कॉपी हो गया", 3)

    def bubble(self, m):
        mine = m["from"] == self.me
        row = ctk.CTkFrame(self.body, fg_color="transparent")
        row.pack(fill="x", pady=3)
        box = ctk.CTkFrame(row, fg_color=U.ACCENT if mine else U.CARD, corner_radius=16,
                           border_width=0 if mine else 1, border_color=U.LINE)
        box.pack(side="right" if mine else "left", padx=6)
        fg = "white" if mine else U.INK
        sub = "#DFFBF6" if mine else U.MUTED

        if m["deleted"]:
            ctk.CTkLabel(box, text="🚫 यह मैसेज हटा दिया गया", text_color=sub,
                         font=U.font(13, False, True)).pack(padx=12, pady=8)
        else:
            if self.group and not mine:
                sender = store.contacts().get(m["from"]) or m["fromName"] or m["from"]
                U.label(box, sender, 11, True, U.ACCENT).pack(anchor="w", padx=12, pady=(6, 0))
            if m["reply"]:
                U.label(box, "↩ " + m["reply"][:90], 11, False, sub, wraplength=260, justify="left").pack(
                    anchor="w", padx=12, pady=(6, 0))
            t = m["type"]
            if t in ("image", "video"):
                img = self.thumb_image(m)
                if img:
                    lbl = ctk.CTkLabel(box, text="", image=img, cursor="hand2")
                else:
                    loading = self.chat.thumbs.get(m["id"]) is None
                    lbl = ctk.CTkLabel(box, text=("लोड हो रहा है…" if loading else
                                                  ("फ़ोटो" if t == "image" else "वीडियो")),
                                       text_color=fg, cursor="hand2", width=160, height=70)
                lbl.pack(padx=8, pady=(8, 2))
                lbl.bind("<Button-1>", lambda e, mm=m: self.open_media(mm))
                cap = ("▶ " if t == "video" else "") + f"{m['name']} • {fmt_size(m['size'])}"
                U.label(box, cap, 11, False, sub, wraplength=260).pack(padx=8)
            elif t == "voice":
                r = ctk.CTkFrame(box, fg_color="transparent")
                r.pack(padx=10, pady=8)
                playing = self.chat.playing_id == m["id"]
                U.icon_button(r, "pause" if playing else "play", lambda mm=m: self.chat.play_voice(mm), 38,
                              "white" if mine else U.ACCENT, U.ACCENT if mine else "white").pack(side="left")
                U.label(r, "वॉइस मैसेज  " + fmt_dur(m["dur"]), 13, False, fg).pack(side="left", padx=10)
            elif t == "file":
                lbl = ctk.CTkLabel(box, text=f"📎 {m['name']}\n{fmt_size(m['size'])} • खोलने के लिए क्लिक करें",
                                   text_color=fg, justify="left", wraplength=260, cursor="hand2")
                lbl.pack(padx=12, pady=8)
                lbl.bind("<Button-1>", lambda e, mm=m: self.open_media(mm))
            else:
                U.label(box, m["text"], 14, False, fg, wraplength=300, justify="left").pack(
                    padx=12, pady=(8, 2), anchor="w")
        stamp = ("संपादित  " if m["edited"] and not m["deleted"] else "") + \
            time.strftime("%H:%M", time.localtime(m["ts"])) + ("  ✓" if mine else "")
        U.label(box, stamp, 10, False, sub).pack(anchor="e", padx=10, pady=(0, 6))
        U.bind_tree(box, "<Button-3>", lambda e, mm=m: self.msg_menu(e, mm))

    def refresh(self):
        try:
            if not self.winfo_exists():
                return
            msgs = self.chat.conversation(self.peer)[-150:]
            sig = (self.chat.version, len(msgs), self.chat.playing_id)
            if sig != self.sig:
                self.sig = sig
                for w in self.body.winfo_children():
                    w.destroy()
                for m in msgs:
                    self.bubble(m)
                self.after(80, lambda: self.body._parent_canvas.yview_moveto(1.0))
            name = self.chat.title(self.peer)
            self.title_lbl.configure(text=name)
            if self.group:
                self.sub_lbl.configure(text=f"{len(self.chat.members(self.peer))} सदस्य")
            else:
                self.sub_lbl.configure(text=f"ID: {self.peer}" + ("  • ब्लॉक" if self.peer in store.blocked() else ""))
            ups = self.chat.uploads_for(self.peer)
            if self.voice is not None:
                txt = f"● रिकॉर्ड हो रहा है  {self.voice.elapsed():.0f}s  (भेजने के लिए माइक फिर दबाइए)"
                if self.voice.elapsed() >= 120:
                    self.toggle_voice()
            elif ups:
                txt = "   ".join(f"⬆ {u['name']} • {u['percent']}%" for u in ups)
            elif self.status and time.time() < self.status_until:
                txt = self.status
            elif self.chat.error:
                txt = "⚠️ " + self.chat.error[:90]
            else:
                txt = ""
            self.up_lbl.configure(text=txt)
            self.chat.mark_read(self.peer)
        except Exception:
            pass
        self.after(700, self.refresh)


# ====================== मुख्य ऐप ======================
DEPTS = [
    ("dial", "डायल", "ID पर कॉल", "phone", "#0F9D8A", True),
    ("chats", "चैट", "फ़ोटो, वीडियो, आवाज़", "chat", "#2563EB", True),
    ("groups", "ग्रुप", "कई लोगों से एक साथ", "people", "#7C3AED", True),
    ("contacts", "कॉन्टैक्ट", "नाम, ब्लॉक, कॉल", "contact", "#EA580C", True),
    ("ai", "AI असिस्टेंट", "कॉल उठाए, कोड जाँचे", "AI", "#0891B2", False),
    ("history", "हिस्ट्री", "कॉल और रिकॉर्डिंग", "history", "#475569", True),
    ("notes", "नोट्स", "कॉल के नोट", "edit", "#CA8A04", True),
    ("settings", "सेटिंग", "Firebase, लॉक", "settings", "#BE185D", True),
]


class App(ctk.CTk):
    def __init__(self):
        super().__init__()
        self.cfg = store.load_cfg()
        sounds.enabled = bool(self.cfg.get("sounds", True))
        self.engine = Engine(self.cfg)
        self.engine.configure()
        self.chat = Chat(self.cfg)
        self.chat.configure()
        self.pages = {}
        self.current = "home"
        self.chat_wins = {}
        self.call_win = None
        self.model_msg = ""
        self._cache = {}
        self.sigs = {}
        self.badges = {}
        self.msg_until = 0.0
        self._prev_phase = "idle"
        self._last_rb = 0.0
        self.lock_frame = None

        self.title("AI Call Guard")
        self.geometry("580x880")
        self.minsize(500, 640)
        self.configure(fg_color=U.BG)

        self.status = ctk.CTkLabel(self, text="", text_color=U.AMBER, fg_color=U.BG, font=U.font(13))
        self.status.pack(side="bottom", fill="x")
        self.container = ctk.CTkFrame(self, fg_color=U.BG, corner_radius=0)
        self.container.pack(fill="both", expand=True)

        self.build_home()
        self.build_dial()
        self.build_chats()
        self.build_groups()
        self.build_contacts()
        self.build_ai()
        self.build_history()
        self.build_notes()
        self.build_settings()
        self.show("home")

        if self.cfg.get("listen"):
            self.listen_sw.select()
            self.engine.set_listening(True)
            if not self.engine.st.listening:
                self.listen_sw.deselect()

        if store.has_pin(self.cfg):
            self.build_lock()

        self.protocol("WM_DELETE_WINDOW", self.on_close)
        self.after(300, self.refresh)

    # ---------- generic ----------
    def make_page(self, key, title, icon, color, icon_is_glyph=True):
        frame = ctk.CTkFrame(self.container, fg_color=U.BG, corner_radius=0)
        head = ctk.CTkFrame(frame, fg_color=U.BG, corner_radius=0)
        head.pack(fill="x", padx=12, pady=(12, 4))
        U.icon_button(head, "back", lambda: self.show("home"), 38, U.CHIP, U.INK, "#D5DCE8").pack(side="left")
        U.tile(head, icon, color, 38, icon_is_glyph).pack(side="left", padx=10)
        U.label(head, title, 20, True).pack(side="left")
        body = ctk.CTkScrollableFrame(frame, fg_color="transparent")
        body.pack(fill="both", expand=True, padx=8, pady=4)
        self.pages[key] = frame
        return body

    def show(self, name):
        for k, f in self.pages.items():
            f.pack_forget()
        self.pages[name].pack(fill="both", expand=True)
        self.current = name
        self.sigs.clear()
        sounds.play("tap")

    def flash(self, msg):
        self.status.configure(text=msg)
        self.msg_until = time.time() + 5

    def field(self, parent, label, value="", show=None):
        U.label(parent, label, 12, False, U.MUTED).pack(anchor="w", padx=14, pady=(8, 0))
        e = U.entry(parent, show=show)
        e.pack(fill="x", padx=14)
        if value:
            e.insert(0, value)
        return e

    # ---------- lock ----------
    def build_lock(self):
        f = ctk.CTkFrame(self, fg_color=U.BG, corner_radius=0)
        f.place(relx=0, rely=0, relwidth=1, relheight=1)
        self.lock_frame = f
        box = ctk.CTkFrame(f, fg_color="transparent")
        box.place(relx=0.5, rely=0.45, anchor="center")
        U.tile(box, "lock", U.ACCENT, 64).pack(pady=8)
        U.label(box, "AI Call Guard", 24, True).pack()
        self.lock_msg = U.label(box, "PIN डालिए", 14, False, U.MUTED)
        self.lock_msg.pack(pady=6)
        self.lock_entry = U.entry(box, "PIN", show="•", width=200, justify="center")
        self.lock_entry.pack(pady=6)
        self.lock_entry.bind("<Return>", lambda e: self.try_unlock())
        U.pill(box, "खोलो", self.try_unlock, width=200).pack(pady=6)
        self.lock_entry.focus()

    def try_unlock(self):
        if store.check_pin(self.cfg, self.lock_entry.get().strip()):
            self.lock_frame.destroy()
            self.lock_frame = None
        else:
            self.lock_msg.configure(text="गलत PIN, दोबारा डालिए", text_color=U.DANGER)
            self.lock_entry.delete(0, "end")
            sounds.play("error")

    # ---------- home ----------
    def build_home(self):
        f = ctk.CTkFrame(self.container, fg_color=U.BG, corner_radius=0)
        self.pages["home"] = f
        sc = ctk.CTkScrollableFrame(f, fg_color="transparent")
        sc.pack(fill="both", expand=True, padx=8, pady=4)

        top = ctk.CTkFrame(sc, fg_color="transparent")
        top.pack(fill="x", padx=6, pady=(8, 6))
        U.tile(top, "AI", U.ACCENT, 48, icon=False).pack(side="left")
        col = ctk.CTkFrame(top, fg_color="transparent")
        col.pack(side="left", padx=12)
        U.label(col, "AI Call Guard", 24, True).pack(anchor="w")
        U.label(col, "कॉल • चैट • AI रिसेप्शनिस्ट", 12, False, U.MUTED).pack(anchor="w")

        c = U.card(sc)
        c.pack(fill="x", padx=6, pady=6)
        r1 = ctk.CTkFrame(c, fg_color="transparent")
        r1.pack(fill="x", padx=16, pady=(14, 0))
        l = ctk.CTkFrame(r1, fg_color="transparent")
        l.pack(side="left")
        U.label(l, "आपका ID", 12, False, U.MUTED).pack(anchor="w")
        U.label(l, self.cfg["my_id"], 30, True, U.ACCENT).pack(anchor="w")
        U.icon_button(r1, "copy", self.copy_id, 38, U.ACCENT_SOFT, U.ACCENT, "#CFEDE8").pack(side="right")
        r2 = ctk.CTkFrame(c, fg_color="transparent")
        r2.pack(fill="x", padx=16, pady=(8, 14))
        self.listen_lbl = U.label(r2, "इंटरनेट से कॉल रिसीव करना: बंद", 13, False, U.MUTED)
        self.listen_lbl.pack(side="left")
        self.listen_sw = ctk.CTkSwitch(r2, text="", command=self.toggle_listen, progress_color=U.ACCENT)
        self.listen_sw.pack(side="right")

        U.label(sc, "विभाग", 15, True, U.MUTED).pack(anchor="w", padx=10, pady=(10, 2))
        grid = ctk.CTkFrame(sc, fg_color="transparent")
        grid.pack(fill="x", padx=2)
        grid.columnconfigure(0, weight=1, uniform="g")
        grid.columnconfigure(1, weight=1, uniform="g")
        for i, (key, title, subt, icon, color, glyph) in enumerate(DEPTS):
            cd = U.card(grid)
            cd.grid(row=i // 2, column=i % 2, padx=6, pady=6, sticky="nsew")
            U.tile(cd, icon, color, 46, glyph).pack(anchor="w", padx=14, pady=(14, 6))
            U.label(cd, title, 16, True).pack(anchor="w", padx=14)
            U.label(cd, subt, 11, False, U.MUTED, wraplength=180, justify="left").pack(
                anchor="w", padx=14, pady=(0, 14))
            U.clickable(cd, lambda k=key: self.show(k))
            if key in ("chats", "groups"):
                b = ctk.CTkLabel(cd, text="0", fg_color=U.DANGER, text_color="white", width=24, height=24,
                                 corner_radius=12, font=U.font(11, True))
                self.badges[key] = b

    def copy_id(self):
        sounds.play("tap")
        self.clipboard_clear()
        self.clipboard_append(self.cfg["my_id"])
        self.flash("ID कॉपी हो गया")

    def toggle_listen(self):
        on = bool(self.listen_sw.get())
        self.engine.set_listening(on)
        if on and not self.engine.st.listening:
            self.listen_sw.deselect()
            on = False
        self.cfg["listen"] = on
        store.save_cfg(self.cfg)

    # ---------- dial ----------
    def build_dial(self):
        body = self.make_page("dial", "डायल", "phone", "#0F9D8A")
        c = U.card(body)
        c.pack(fill="x", padx=6, pady=6)
        self.num = ctk.CTkEntry(c, justify="center", font=U.font(30, True), height=60,
                                placeholder_text="सामने वाले का ID", fg_color="white",
                                border_color=U.LINE, text_color=U.INK, corner_radius=14)
        self.num.pack(fill="x", padx=16, pady=(16, 8))
        grid = ctk.CTkFrame(c, fg_color="transparent")
        grid.pack(pady=4)
        for i, k in enumerate("123456789"):
            ctk.CTkButton(grid, text=k, width=90, height=60, font=U.font(24), fg_color=U.CHIP,
                          text_color=U.INK, hover_color="#D5DCE8", corner_radius=30,
                          command=lambda ch=k: self.key(ch)).grid(row=i // 3, column=i % 3, padx=6, pady=5)
        ctk.CTkButton(grid, text="⌫", width=90, height=60, font=U.font(24), fg_color=U.CHIP,
                      text_color=U.INK, hover_color="#D5DCE8", corner_radius=30,
                      command=self.back).grid(row=3, column=0, padx=6, pady=5)
        ctk.CTkButton(grid, text="0", width=90, height=60, font=U.font(24), fg_color=U.CHIP,
                      text_color=U.INK, hover_color="#D5DCE8", corner_radius=30,
                      command=lambda: self.key("0")).grid(row=3, column=1, padx=6, pady=5)
        U.icon_button(grid, "phone", self.do_call, 60, U.GREEN).grid(row=3, column=2, padx=6, pady=5)
        U.pill(c, "वीडियो कॉल", lambda: self.flash("वीडियो कॉल अगले अपडेट में आ रही है"),
               U.VIOLET).pack(fill="x", padx=16, pady=(8, 4))
        U.label(c, "8 अंक का ID (इंटरनेट कॉल). Android ऐप वाले इसी ID से जुड़ते हैं.", 11, False, U.MUTED,
                wraplength=420).pack(pady=(4, 14))

    def key(self, ch):
        sounds.dtmf(ch)
        self.num.insert("end", ch)

    def back(self):
        sounds.play("tap")
        self.num.delete(len(self.num.get()) - 1, "end")

    def do_call(self):
        n = "".join(c for c in self.num.get() if c.isdigit())
        if len(n) < 4:
            self.flash("सही ID डालिए")
            return
        sounds.play("tap")
        self.engine.dial(n)

    # ---------- chats ----------
    def peer_row(self, parent, p):
        ch = self.chat
        me = self.cfg["my_id"]
        conv = ch.conversation(p)
        last = conv[-1] if conv else None
        un = ch.unread(p)
        name = ch.title(p)
        group = p.startswith("g:")
        row = ctk.CTkFrame(parent, fg_color=U.CARD, corner_radius=16, border_width=1, border_color=U.LINE)
        row.pack(fill="x", pady=4, padx=2)
        U.avatar(row, name, 44, group).pack(side="left", padx=10, pady=10)
        col = ctk.CTkFrame(row, fg_color="transparent")
        col.pack(side="left", fill="x", expand=True)
        star = "★ " if p in store.pinned() else ""
        U.label(col, star + name, 15, True, anchor="w").pack(fill="x")
        if last:
            who = ""
            if group and last["from"] != me:
                who = (store.contacts().get(last["from"]) or last["fromName"] or last["from"]) + ": "
            elif last["from"] == me:
                who = "आप: "
            sub = who + preview(last)
        else:
            sub = f"{len(ch.members(p))} सदस्य" if group else f"ID: {p}"
        U.label(col, sub[:50], 12, False, U.MUTED, anchor="w").pack(fill="x")
        if un:
            ctk.CTkLabel(row, text=str(un), fg_color=U.ACCENT, text_color="white", width=24, height=24,
                         corner_radius=12, font=U.font(11, True)).pack(side="right", padx=12)
        U.clickable(row, lambda pp=p: self.open_chat(pp))

        def menu(e, pp=p):
            m = tk.Menu(self, tearoff=0)
            m.add_command(label="पिन हटाओ" if pp in store.pinned() else "पिन करो",
                          command=lambda: (store.toggle_pin(pp), self.sigs.clear()))
            if not pp.startswith("g:"):
                m.add_command(label="नाम बदलो", command=lambda: self.rename_contact(pp))
                bl = pp in store.blocked()
                m.add_command(label="अनब्लॉक" if bl else "ब्लॉक",
                              command=lambda: (store.set_blocked(pp, not bl), self.sigs.clear()))
            m.tk_popup(e.x_root, e.y_root)

        U.bind_tree(row, "<Button-3>", menu)

    def rename_contact(self, pid):
        v = ctk.CTkInputDialog(text="नाम:", title="कॉन्टैक्ट का नाम").get_input()
        if v is not None:
            store.set_contact(pid, v)
            self.chat.version += 1
            self.sigs.clear()

    def build_chats(self):
        body = self.make_page("chats", "चैट", "chat", "#2563EB")
        c = U.card(body)
        c.pack(fill="x", padx=6, pady=6)
        r = ctk.CTkFrame(c, fg_color="transparent")
        r.pack(fill="x", padx=14, pady=(12, 4))
        U.label(r, "आवाज़ें (sounds)", 14, True).pack(side="left")
        self.snd_sw = ctk.CTkSwitch(r, text="", progress_color=U.ACCENT, command=self.toggle_sounds)
        self.snd_sw.pack(side="right")
        if sounds.enabled:
            self.snd_sw.select()
        U.label(c, "डायल, चैट और कॉल की आवाज़ें.", 11, False, U.MUTED).pack(anchor="w", padx=14, pady=(0, 12))

        c2 = U.card(body)
        c2.pack(fill="x", padx=6, pady=6)
        U.label(c2, "नई चैट", 16, True).pack(anchor="w", padx=14, pady=(12, 4))
        r2 = ctk.CTkFrame(c2, fg_color="transparent")
        r2.pack(fill="x", padx=14, pady=(0, 12))
        self.new_id = U.entry(r2, "सामने वाले का ID")
        self.new_id.pack(side="left", fill="x", expand=True)
        U.icon_button(r2, "send", self.open_new_chat, 40, U.ACCENT).pack(side="left", padx=(8, 0))

        c3 = U.card(body)
        c3.pack(fill="x", padx=6, pady=6)
        U.label(c3, "आपकी चैट्स", 16, True).pack(anchor="w", padx=14, pady=(12, 0))
        U.label(c3, "राइट-क्लिक: पिन / नाम बदलो / ब्लॉक", 11, False, U.MUTED).pack(anchor="w", padx=14)
        self.chat_search = U.entry(c3, "चैट खोजें")
        self.chat_search.pack(fill="x", padx=14, pady=8)
        self.chat_note = U.label(c3, "", 12, False, U.AMBER, wraplength=420)
        self.chat_note.pack(anchor="w", padx=14)
        self.chat_list = ctk.CTkFrame(c3, fg_color="transparent")
        self.chat_list.pack(fill="x", padx=10, pady=(4, 12))

    def toggle_sounds(self):
        on = bool(self.snd_sw.get())
        sounds.enabled = on
        self.cfg["sounds"] = on
        store.save_cfg(self.cfg)
        if on:
            sounds.play("receive")

    def open_new_chat(self):
        p = "".join(c for c in self.new_id.get() if c.isdigit())
        if len(p) < 4:
            self.flash("सही ID डालिए")
            return
        if p == self.cfg["my_id"]:
            self.flash("अपने आप से चैट नहीं कर सकते")
            return
        self.new_id.delete(0, "end")
        self.open_chat(p)

    def open_chat(self, peer):
        self.chat.add_peer(peer)
        w = self.chat_wins.get(peer)
        if w is not None and w.winfo_exists():
            w.lift()
            return
        self.chat_wins[peer] = ChatWindow(self, peer)

    # ---------- groups ----------
    def build_groups(self):
        body = self.make_page("groups", "ग्रुप", "people", "#7C3AED")
        c = U.card(body)
        c.pack(fill="x", padx=6, pady=6)
        U.label(c, "नया ग्रुप", 16, True).pack(anchor="w", padx=14, pady=(12, 0))
        self.g_name = self.field(c, "ग्रुप का नाम")
        self.g_members = self.field(c, "सदस्यों की IDs (कॉमा से अलग)")
        U.pill(c, "ग्रुप बनाओ", self.make_group, U.VIOLET).pack(fill="x", padx=14, pady=14)

        c2 = U.card(body)
        c2.pack(fill="x", padx=6, pady=6)
        U.label(c2, "आपके ग्रुप", 16, True).pack(anchor="w", padx=14, pady=(12, 4))
        self.group_list = ctk.CTkFrame(c2, fg_color="transparent")
        self.group_list.pack(fill="x", padx=10, pady=(0, 12))

    def make_group(self):
        name = self.g_name.get().strip()
        ids = ["".join(ch for ch in x if ch.isdigit()) for x in self.g_members.get().split(",")]
        ids = [x for x in ids if len(x) >= 4]
        if not name or not ids:
            self.flash("ग्रुप का नाम और कम से कम एक ID डालिए")
            return

        def done(p):
            if p:
                self.after(0, lambda: (self.g_name.delete(0, "end"), self.g_members.delete(0, "end"),
                                       self.open_chat(p)))
            else:
                self.after(0, lambda: self.flash("ग्रुप नहीं बन पाया"))

        self.chat.create_group(name, ids, done)

    # ---------- contacts ----------
    def build_contacts(self):
        body = self.make_page("contacts", "कॉन्टैक्ट", "contact", "#EA580C")
        c = U.card(body)
        c.pack(fill="x", padx=6, pady=6)
        U.label(c, "नया कॉन्टैक्ट", 16, True).pack(anchor="w", padx=14, pady=(12, 0))
        self.c_id = self.field(c, "ID")
        self.c_name = self.field(c, "नाम")
        U.pill(c, "सेव करो", self.save_contact, U.ACCENT).pack(fill="x", padx=14, pady=14)

        c2 = U.card(body)
        c2.pack(fill="x", padx=6, pady=6)
        U.label(c2, "कॉन्टैक्ट्स", 16, True).pack(anchor="w", padx=14, pady=(12, 4))
        self.contact_list = ctk.CTkFrame(c2, fg_color="transparent")
        self.contact_list.pack(fill="x", padx=10, pady=(0, 12))

        c3 = U.card(body)
        c3.pack(fill="x", padx=6, pady=6)
        U.label(c3, "ब्लॉक की गई IDs", 16, True).pack(anchor="w", padx=14, pady=(12, 0))
        U.label(c3, "इनकी कॉल busy हो जाती है और चैट मैसेज नहीं आते.", 11, False, U.MUTED).pack(anchor="w", padx=14)
        r = ctk.CTkFrame(c3, fg_color="transparent")
        r.pack(fill="x", padx=14, pady=8)
        self.b_id = U.entry(r, "ID")
        self.b_id.pack(side="left", fill="x", expand=True)
        U.icon_button(r, "block", self.add_block, 40, U.DANGER).pack(side="left", padx=(8, 0))
        self.block_list = ctk.CTkFrame(c3, fg_color="transparent")
        self.block_list.pack(fill="x", padx=10, pady=(0, 12))

    def save_contact(self):
        pid = "".join(ch for ch in self.c_id.get() if ch.isdigit())
        name = self.c_name.get().strip()
        if len(pid) < 4 or not name:
            self.flash("ID और नाम दोनों डालिए")
            return
        store.set_contact(pid, name)
        self.c_id.delete(0, "end")
        self.c_name.delete(0, "end")
        self.chat.version += 1
        self.sigs.clear()

    def add_block(self):
        pid = "".join(ch for ch in self.b_id.get() if ch.isdigit())
        if len(pid) >= 4:
            store.set_blocked(pid, True)
            self.b_id.delete(0, "end")
            self.sigs.clear()

    def fill_contacts(self):
        for w in self.contact_list.winfo_children():
            w.destroy()
        cs = sorted(store.contacts().items(), key=lambda x: x[1].lower())
        if not cs:
            U.label(self.contact_list, "अभी कोई कॉन्टैक्ट नहीं।", 13, False, U.MUTED).pack(pady=6)
        bl = store.blocked()
        for pid, name in cs:
            row = ctk.CTkFrame(self.contact_list, fg_color=U.BG, corner_radius=14)
            row.pack(fill="x", pady=4)
            U.avatar(row, name, 40).pack(side="left", padx=10, pady=8)
            col = ctk.CTkFrame(row, fg_color="transparent")
            col.pack(side="left", fill="x", expand=True)
            U.label(col, name + ("  🚫" if pid in bl else ""), 14, True, anchor="w").pack(fill="x")
            U.label(col, f"ID: {pid}", 11, False, U.MUTED, anchor="w").pack(fill="x")
            U.icon_button(row, "delete", lambda p=pid: (store.set_contact(p, ""), self.sigs.clear()),
                          32, U.CHIP, U.DANGER, "#D5DCE8").pack(side="right", padx=(2, 8))
            U.icon_button(row, "block", lambda p=pid: (store.set_blocked(p, p not in store.blocked()),
                                                      self.sigs.clear()),
                          32, U.CHIP, U.AMBER, "#D5DCE8").pack(side="right", padx=2)
            U.icon_button(row, "video", lambda: self.flash("वीडियो कॉल अगले अपडेट में आ रही है"),
                          32, U.CHIP, U.VIOLET, "#D5DCE8").pack(side="right", padx=2)
            U.icon_button(row, "phone", lambda p=pid: self.engine.dial(p), 32, U.GREEN).pack(side="right", padx=2)
            U.icon_button(row, "chat", lambda p=pid: self.open_chat(p), 32, U.ACCENT).pack(side="right", padx=2)

    def fill_blocked(self):
        for w in self.block_list.winfo_children():
            w.destroy()
        for pid in sorted(store.blocked()):
            r = ctk.CTkFrame(self.block_list, fg_color="transparent")
            r.pack(fill="x", pady=2)
            U.label(r, "🚫 " + (store.contacts().get(pid) or pid), 13).pack(side="left", padx=6)
            U.icon_button(r, "close", lambda p=pid: (store.set_blocked(p, False), self.sigs.clear()),
                          28, U.CHIP, U.INK, "#D5DCE8").pack(side="right", padx=6)

    # ---------- AI ----------
    def build_ai(self):
        body = self.make_page("ai", "AI असिस्टेंट", "AI", "#0891B2", icon_is_glyph=False)
        c = U.card(body)
        c.pack(fill="x", padx=6, pady=6)
        self.ai_sw = ctk.CTkSwitch(c, text="AI चालू (आने वाली कॉल AI उठाए)", progress_color=U.ACCENT,
                                   text_color=U.INK, command=self.save_ai)
        self.ai_sw.pack(anchor="w", padx=14, pady=(14, 4))
        if self.cfg["ai_mode"]:
            self.ai_sw.select()
        self.e_name = self.field(c, "आपका नाम (AI यही बोलेगा, चैट में भी दिखेगा)", self.cfg["name"])
        self.e_code = self.field(c, "सीक्रेट कोड (कम से कम 4 अंक)", self.cfg["code"], show="•")
        self.e_trusted = self.field(c, "भरोसेमंद IDs (कॉमा से अलग, इनकी कॉल सीधी आएगी)", self.cfg["trusted"])
        U.pill(c, "सेव करो", self.save_ai, U.ACCENT).pack(fill="x", padx=14, pady=14)

        c2 = U.card(body)
        c2.pack(fill="x", padx=6, pady=6)
        U.label(c2, "आवाज़ पहचान मॉडल (हिंदी, ~42 MB)", 15, True).pack(anchor="w", padx=14, pady=(12, 2))
        self.model_lbl = U.label(c2, "", 12, False, U.MUTED, wraplength=440, justify="left")
        self.model_lbl.pack(anchor="w", padx=14)
        U.pill(c2, "मॉडल डाउनलोड करो", self.download_model, U.VIOLET).pack(fill="x", padx=14, pady=12)

        c3 = U.card(body)
        c3.pack(fill="x", padx=6, pady=6)
        U.label(c3, "लाइव AI लॉग", 15, True).pack(anchor="w", padx=14, pady=(12, 4))
        self.log_box = ctk.CTkTextbox(c3, height=240, fg_color="white", text_color=U.INK,
                                      border_width=1, border_color=U.LINE)
        self.log_box.pack(fill="x", padx=14, pady=(0, 14))
        self.log_box.configure(state="disabled")

    def save_ai(self):
        c = self.cfg
        c["ai_mode"] = bool(self.ai_sw.get())
        c["name"] = self.e_name.get().strip()
        code = "".join(ch for ch in self.e_code.get() if ch.isdigit())
        if len(code) >= 4:
            c["code"] = code
        else:
            self.flash("कोड कम से कम 4 अंक का हो")
        c["trusted"] = self.e_trusted.get().strip()
        store.save_cfg(c)
        self.flash("सेव हो गया")

    def download_model(self):
        if store.model_ready():
            self.model_msg = "✅ पहले से तैयार है"
            return

        def run():
            try:
                zp = store.APP_DIR / "model.zip"
                with requests.get(store.MODEL_URL, stream=True, timeout=30) as r:
                    total = int(r.headers.get("content-length", 0))
                    read = 0
                    with open(zp, "wb") as f:
                        for chunk in r.iter_content(1 << 15):
                            f.write(chunk)
                            read += len(chunk)
                            if total:
                                self.model_msg = f"डाउनलोड हो रहा है… {read * 90 // total}%"
                self.model_msg = "खोला जा रहा है…"
                with zipfile.ZipFile(zp) as z:
                    z.extractall(store.APP_DIR)
                zp.unlink()
                self.model_msg = "✅ तैयार है — caller बोलकर भी कोड बता सकेगा"
            except Exception as e:
                self.model_msg = f"⚠️ {e}"

        threading.Thread(target=run, daemon=True).start()

    # ---------- history ----------
    def build_history(self):
        body = self.make_page("history", "हिस्ट्री", "history", "#475569")
        c = U.card(body)
        c.pack(fill="x", padx=6, pady=6)
        U.label(c, "कॉल हिस्ट्री", 16, True).pack(anchor="w", padx=14, pady=(12, 4))
        self.hist_box = ctk.CTkTextbox(c, height=260, fg_color="white", text_color=U.INK,
                                       border_width=1, border_color=U.LINE)
        self.hist_box.pack(fill="x", padx=14, pady=(0, 14))
        self.hist_box.configure(state="disabled")

        c2 = U.card(body)
        c2.pack(fill="x", padx=6, pady=6)
        r = ctk.CTkFrame(c2, fg_color="transparent")
        r.pack(fill="x", padx=14, pady=(12, 4))
        U.label(r, "कॉल रिकॉर्डिंग्स", 16, True).pack(side="left")
        U.icon_button(r, "folder", self.open_rec, 34, U.CHIP, U.INK, "#D5DCE8").pack(side="right")
        self.rec_list = ctk.CTkFrame(c2, fg_color="transparent")
        self.rec_list.pack(fill="x", padx=10, pady=(0, 12))

    def open_rec(self):
        store.REC_DIR.mkdir(parents=True, exist_ok=True)
        try:
            os.startfile(str(store.REC_DIR))
        except Exception:
            pass

    def fill_recordings(self):
        for w in self.rec_list.winfo_children():
            w.destroy()
        store.REC_DIR.mkdir(parents=True, exist_ok=True)
        files = sorted(store.REC_DIR.glob("*.wav"), key=lambda p: p.stat().st_mtime, reverse=True)
        if not files:
            U.label(self.rec_list, "अभी कोई रिकॉर्डिंग नहीं। कॉल में रिकॉर्ड बटन दबाइए.", 12, False, U.MUTED).pack(pady=6)
        for f in files[:30]:
            secs = max(0, (f.stat().st_size - 44) // 32000)
            row = ctk.CTkFrame(self.rec_list, fg_color=U.BG, corner_radius=12)
            row.pack(fill="x", pady=3)
            col = ctk.CTkFrame(row, fg_color="transparent")
            col.pack(side="left", padx=10, pady=6)
            U.label(col, f.stem.replace("call_", ""), 12, True, anchor="w").pack(anchor="w")
            U.label(col, f"{secs} सेकंड", 11, False, U.MUTED).pack(anchor="w")
            U.icon_button(row, "delete", lambda p=f: (p.unlink(missing_ok=True), self.sigs.clear()),
                          32, U.CHIP, U.DANGER, "#D5DCE8").pack(side="right", padx=(2, 8))
            U.icon_button(row, "play", lambda p=f: os.startfile(str(p)), 32, U.ACCENT).pack(side="right", padx=2)

    # ---------- notes ----------
    def build_notes(self):
        body = self.make_page("notes", "नोट्स", "edit", "#CA8A04")
        c = U.card(body)
        c.pack(fill="x", padx=6, pady=6)
        U.label(c, "नया नोट", 16, True).pack(anchor="w", padx=14, pady=(12, 4))
        self.note_new = ctk.CTkTextbox(c, height=90, fg_color="white", text_color=U.INK,
                                       border_width=1, border_color=U.LINE)
        self.note_new.pack(fill="x", padx=14)
        r = ctk.CTkFrame(c, fg_color="transparent")
        r.pack(fill="x", padx=14, pady=12)
        U.pill(r, "नोट सेव करो", self.save_note, U.ACCENT).pack(side="left", padx=(0, 8))
        U.pill(r, "आखिरी नोट हटाओ", self.del_note, U.CHIP, U.INK).pack(side="left")
        c2 = U.card(body)
        c2.pack(fill="x", padx=6, pady=6)
        U.label(c2, "सेव किए हुए नोट्स", 16, True).pack(anchor="w", padx=14, pady=(12, 4))
        self.notes_box = ctk.CTkTextbox(c2, height=320, fg_color="white", text_color=U.INK,
                                        border_width=1, border_color=U.LINE)
        self.notes_box.pack(fill="x", padx=14, pady=(0, 14))
        self.notes_box.configure(state="disabled")

    def save_note(self):
        t = self.note_new.get("1.0", "end").strip()
        if t:
            store.add_note(f"{store.now_str()}\n{t}")
            self.note_new.delete("1.0", "end")

    def del_note(self):
        store.delete_first_note()

    # ---------- settings ----------
    def build_settings(self):
        body = self.make_page("settings", "सेटिंग", "settings", "#BE185D")
        c = U.card(body)
        c.pack(fill="x", padx=6, pady=6)
        U.label(c, "Firebase सेटअप (Android ऐप वाला ही प्रोजेक्ट)", 16, True).pack(anchor="w", padx=14, pady=(12, 2))
        U.label(c, "google-services.json में \"project_id\" की value यहाँ डालो.\nAPI key खाली छोड़ सकते हो.",
                12, False, U.MUTED, wraplength=440, justify="left").pack(anchor="w", padx=14)
        self.e_proj = self.field(c, "Firebase Project ID", self.cfg["project_id"])
        self.e_key = self.field(c, "API key (optional)", self.cfg["api_key"])
        U.pill(c, "सेव करो", self.save_setup, U.ACCENT).pack(fill="x", padx=14, pady=14)

        c2 = U.card(body)
        c2.pack(fill="x", padx=6, pady=6)
        U.label(c2, "ऐप लॉक", 16, True).pack(anchor="w", padx=14, pady=(12, 2))
        U.label(c2, "ऐप खोलते समय 4 अंक का PIN. (सिर्फ़ ताला, डेटा encrypt नहीं करता.)", 12, False, U.MUTED,
                wraplength=440, justify="left").pack(anchor="w", padx=14)
        r = ctk.CTkFrame(c2, fg_color="transparent")
        r.pack(fill="x", padx=14, pady=12)
        U.pill(r, "PIN लगाओ / बदलो", self.set_pin_ui, U.VIOLET).pack(side="left", padx=(0, 8))
        U.pill(r, "PIN हटाओ", self.clear_pin_ui, U.CHIP, U.INK).pack(side="left")

    def save_setup(self):
        self.cfg["project_id"] = self.e_proj.get().strip()
        self.cfg["api_key"] = self.e_key.get().strip()
        store.save_cfg(self.cfg)
        self.engine.configure()
        self.chat.configure()
        self.flash("सेटअप सेव हुआ")

    def set_pin_ui(self):
        v = ctk.CTkInputDialog(text="नया PIN (4 अंक):", title="PIN").get_input()
        if v is None:
            return
        v = v.strip()
        if len(v) == 4 and v.isdigit():
            store.set_pin(self.cfg, v)
            self.flash("PIN लग गया")
        else:
            self.flash("PIN 4 अंकों का होना चाहिए")

    def clear_pin_ui(self):
        if not store.has_pin(self.cfg):
            self.flash("PIN लगा ही नहीं है")
            return
        v = ctk.CTkInputDialog(text="अभी का PIN डालिए:", title="PIN हटाओ").get_input()
        if v is not None and store.check_pin(self.cfg, v.strip()):
            store.clear_pin(self.cfg)
            self.flash("PIN हट गया")
        else:
            self.flash("गलत PIN")

    # ---------- toast ----------
    def show_toast(self, ev):
        t = ctk.CTkToplevel(self)
        t.overrideredirect(True)
        t.attributes("-topmost", True)
        t.configure(fg_color=U.CARD)
        w, h = 340, 92
        sw, sh = t.winfo_screenwidth(), t.winfo_screenheight()
        t.geometry(f"{w}x{h}+{sw - w - 20}+{sh - h - 80}")
        U.label(t, ev["title"], 14, True, U.ACCENT).pack(anchor="w", padx=14, pady=(10, 0))
        U.label(t, ev["text"][:140], 12, False, U.INK, wraplength=310, justify="left").pack(anchor="w", padx=14)

        def go(e=None):
            try:
                t.destroy()
            except Exception:
                pass
            if ev.get("peer"):
                self.open_chat(ev["peer"])

        t.bind("<Button-1>", go)
        t.after(5500, lambda: t.winfo_exists() and t.destroy())

    # ---------- refresh loop ----------
    def set_box(self, box, key, text):
        if self._cache.get(key) != text:
            self._cache[key] = text
            box.configure(state="normal")
            box.delete("1.0", "end")
            box.insert("1.0", text)
            box.configure(state="disabled")

    def fill_peers(self, frame, peers, key):
        sig = (key, self.chat.version, self.chat.read_ver, tuple(peers))
        if self.sigs.get(key) == sig:
            return
        self.sigs[key] = sig
        for w in frame.winfo_children():
            w.destroy()
        if not peers:
            U.label(frame, "अभी कुछ नहीं। ऊपर से शुरू कीजिए.", 13, False, U.MUTED).pack(pady=14)
        for p in peers:
            self.peer_row(frame, p)

    def refresh(self):
        try:
            st = self.engine.st
            self.listen_lbl.configure(
                text="इंटरनेट से कॉल रिसीव करना: चालू" if st.listening else "इंटरनेट से कॉल रिसीव करना: बंद",
                text_color=U.ACCENT if st.listening else U.MUTED)

            if st.phase != self._prev_phase:
                if st.phase == "active":
                    sounds.play("call_connect")
                elif st.phase == "idle" and self._prev_phase != "idle":
                    sounds.play("call_end")
                self._prev_phase = st.phase
            if st.phase == "outgoing" and time.time() - self._last_rb > 4:
                self._last_rb = time.time()
                sounds.play("ringback")

            if st.phase != "idle":
                if self.call_win is None or not self.call_win.winfo_exists():
                    self.call_win = CallWindow(self, self.engine)
                self.call_win.update_view()
            else:
                if self.call_win is not None and self.call_win.winfo_exists():
                    self.call_win.destroy()
                    self.call_win = None
                if st.last_msg:
                    self.flash(st.last_msg)
                    st.last_msg = ""
            if time.time() > self.msg_until:
                self.status.configure(text="")

            for ev in self.chat.pop_events() + self.engine.pop_events():
                self.show_toast(ev)

            # home badges
            peers = self.chat.peers()
            for key, group in (("chats", False), ("groups", True)):
                n = sum(self.chat.unread(p) for p in peers if p.startswith("g:") == group)
                b = self.badges.get(key)
                if b is not None:
                    if n > 0:
                        b.configure(text=str(n))
                        b.place(relx=1.0, x=-12, y=12, anchor="ne")
                    else:
                        b.place_forget()

            cur = self.current
            if cur == "chats":
                q = self.chat_search.get().strip().lower()
                ps = [p for p in peers if not p.startswith("g:") and (not q or q in self.chat.title(p).lower())]
                self.fill_peers(self.chat_list, ps, "chats:" + q)
                self.chat_note.configure(text=("⚠️ " + self.chat.error[:110]) if self.chat.error else "")
            elif cur == "groups":
                self.fill_peers(self.group_list, [p for p in peers if p.startswith("g:")], "groups")
            elif cur == "contacts":
                sig = ("contacts", tuple(sorted(store.contacts().items())), tuple(sorted(store.blocked())))
                if self.sigs.get("contacts") != sig:
                    self.sigs["contacts"] = sig
                    self.fill_contacts()
                    self.fill_blocked()
            elif cur == "ai":
                self.model_lbl.configure(
                    text=self.model_msg or ("✅ तैयार है — caller बोलकर भी कोड बता सकेगा" if store.model_ready()
                                            else "डाउनलोड नहीं है — बिना इसके caller को कीपैड से कोड डालना पड़ेगा"))
                self.set_box(self.log_box, "log", "\n\n".join(st.log[:25]) or "अभी तक कोई AI कॉल नहीं हुई।")
            elif cur == "history":
                data = store.load_data()
                self.set_box(self.hist_box, "hist", "\n\n".join(data["history"]) or "अभी कोई कॉल नहीं।")
                n = len(list(store.REC_DIR.glob("*.wav"))) if store.REC_DIR.exists() else 0
                if self.sigs.get("rec") != n:
                    self.sigs["rec"] = n
                    self.fill_recordings()
            elif cur == "notes":
                data = store.load_data()
                self.set_box(self.notes_box, "notes", "\n\n— — —\n\n".join(data["notes"]) or "अभी कोई नोट नहीं।")
        except Exception:
            pass
        self.after(400, self.refresh)

    def on_close(self):
        try:
            self.engine.hangup()
        except Exception:
            pass
        self.destroy()
        os._exit(0)


if __name__ == "__main__":
    App().mainloop()
