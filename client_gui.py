# client_gui.py
# Lynk — Local Network Clipboard & File Sync
# A simple Tkinter GUI client for the Lynk server.

import socket
import threading
import json
import time
import os
import base64
import sys
import tkinter as tk
from tkinter import scrolledtext, filedialog, messagebox
from tkinter.simpledialog import askstring

from common import (LOCALHOST, SERVER_PORT, discover_server, read_lines,
                    save_received, send_msg)

# ─── Main Application ─────────────────────────────────────

class LynkApp:

    def __init__(self, root, local=False):
        self.root = root
        self.local = local   # Server is on this computer
        self.root.title("Lynk")
        self.root.geometry("700x520")
        self.root.minsize(500, 380)
        self.root.configure(bg="#ffffff")

        # Session state
        self.tcp_sock     = None    # TCP connection to the server
        self.device_id    = None    # Our ID assigned by the server
        self.current_room = "general"

        self._build_ui()

        # Connect in a background thread so the window doesn't freeze
        threading.Thread(target=self._connect, daemon=True).start()

    # ─── Build UI ─────────────────────────────────────────

    def _build_ui(self):
        """
        Layout — 3 rows:
          Row 0: info bar (status + room)
          Row 1: main area (device/room lists on left, message feed on right)
          Row 2: input bar (text entry + buttons)
        """

        # ── Row 0: Info bar ────────────────────────────────
        # A simple grey bar showing connection status and current room

        info = tk.Frame(self.root, bg="#dddddd", height=30)
        info.grid(row=0, column=0, sticky="ew")
        info.grid_propagate(False)

        self.status_label = tk.Label(
            info, text="Connecting...",
            bg="#dddddd", fg="#333333",
            font=("Arial", 9), anchor="w"
        )
        self.status_label.pack(side=tk.LEFT, padx=8)

        self.room_label = tk.Label(
            info, text="Room: general",
            bg="#dddddd", fg="#333333",
            font=("Arial", 9, "bold"), anchor="e"
        )
        self.room_label.pack(side=tk.RIGHT, padx=8)

        # ── Row 1: Main area ───────────────────────────────

        self.root.grid_rowconfigure(1, weight=1)   # This row stretches vertically
        self.root.grid_columnconfigure(0, weight=1)

        main = tk.Frame(self.root, bg="#ffffff")
        main.grid(row=1, column=0, sticky="nsew", padx=8, pady=4)
        main.grid_rowconfigure(0, weight=1)
        main.grid_columnconfigure(1, weight=1)   # Message area stretches horizontally

        # Left side: device list + room list
        # These are simple Listbox widgets — just a scrollable list of text

        left = tk.Frame(main, bg="#ffffff", width=140)
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 6))
        left.grid_propagate(False)

        tk.Label(left, text="Devices", font=("Arial", 9, "bold"),
                 bg="#ffffff", fg="#555555", anchor="w").pack(fill=tk.X, pady=(4, 2))

        self.device_listbox = tk.Listbox(
            left, font=("Courier", 9),
            height=6, borderwidth=1, relief=tk.SUNKEN,
            selectmode=tk.BROWSE, activestyle="none"
        )
        self.device_listbox.pack(fill=tk.X)

        tk.Label(left, text="Rooms", font=("Arial", 9, "bold"),
                 bg="#ffffff", fg="#555555", anchor="w").pack(fill=tk.X, pady=(10, 2))

        self.room_listbox = tk.Listbox(
            left, font=("Courier", 9),
            borderwidth=1, relief=tk.SUNKEN,
            selectmode=tk.BROWSE, activestyle="none"
        )
        self.room_listbox.pack(fill=tk.BOTH, expand=True)

        tk.Label(left, text="double-click to join",
                 font=("Arial", 7), fg="#aaaaaa", bg="#ffffff").pack(pady=(2, 0))

        # Double-clicking a room in the list joins it
        self.room_listbox.bind("<Double-Button-1>", self._on_room_click)

        # Right side: message feed
        # ScrolledText = a Text widget with a built-in scrollbar
        # state=DISABLED means users cannot type in it — we control content via code

        self.message_area = scrolledtext.ScrolledText(
            main,
            font=("Courier", 10),
            state=tk.DISABLED,     # Read only
            wrap=tk.WORD,          # Wrap long lines at word boundaries
            borderwidth=1,
            relief=tk.SUNKEN,
            bg="#fafafa"
        )
        self.message_area.grid(row=0, column=1, sticky="nsew")

        # Colour tags for different message types
        # When we call _append(text, tag), the tag sets the text colour
        self.message_area.tag_config("system",    foreground="#999999")  # grey
        self.message_area.tag_config("sent",      foreground="#1a7a1a")  # green  — your own messages
        self.message_area.tag_config("room",      foreground="#1a50a0")  # blue   — room messages
        self.message_area.tag_config("broadcast", foreground="#b36200")  # orange — broadcast
        self.message_area.tag_config("direct",    foreground="#7b1fa2")  # purple — direct messages
        self.message_area.tag_config("file",      foreground="#00695c")  # teal   — file transfers
        self.message_area.tag_config("error",     foreground="#c62828")  # red    — errors

        # ── Row 2: Input bar ───────────────────────────────

        input_bar = tk.Frame(self.root, bg="#eeeeee", pady=6)
        input_bar.grid(row=2, column=0, sticky="ew", padx=8, pady=(0, 6))
        input_bar.grid_columnconfigure(0, weight=1)

        # Top row: text entry + Send button
        top_row = tk.Frame(input_bar, bg="#eeeeee")
        top_row.grid(row=0, column=0, sticky="ew", pady=(0, 4))
        top_row.grid_columnconfigure(0, weight=1)

        self.input_field = tk.Entry(top_row, font=("Arial", 11), relief=tk.SUNKEN)
        self.input_field.grid(row=0, column=0, sticky="ew", padx=(0, 6), ipady=4)
        self.input_field.bind("<Return>", lambda e: self._on_send())  # Enter key sends

        tk.Button(
            top_row, text="Send",
            font=("Arial", 10, "bold"),
            width=8, relief=tk.RAISED,
            command=self._on_send
        ).grid(row=0, column=1)

        # Bottom row: room entry + Join + Send File
        bottom_row = tk.Frame(input_bar, bg="#eeeeee")
        bottom_row.grid(row=1, column=0, sticky="ew")

        tk.Label(bottom_row, text="Room:", bg="#eeeeee",
                 font=("Arial", 9)).pack(side=tk.LEFT)

        self.room_entry = tk.Entry(bottom_row, font=("Arial", 10),
                                   width=14, relief=tk.SUNKEN)
        self.room_entry.pack(side=tk.LEFT, padx=(4, 4), ipady=2)
        self.room_entry.insert(0, "general")

        tk.Button(
            bottom_row, text="Join",
            font=("Arial", 9), relief=tk.RAISED,
            padx=8, command=self._on_join
        ).pack(side=tk.LEFT, padx=(0, 12))

        tk.Button(
            bottom_row, text="Send File",
            font=("Arial", 9), relief=tk.RAISED,
            padx=8, command=self._on_file_button
        ).pack(side=tk.LEFT)

    # ─── Connection ───────────────────────────────────────

    def _connect(self):
        """
        Runs in a background thread.
        Tries UDP discovery first, then falls back to manual IP entry.
        """
        self._set_status("Searching for server on network...")
        if self.local:
            server_ip, server_port = LOCALHOST, SERVER_PORT
        else:
            server_ip, server_port = discover_server()

        if not server_ip:
            server_ip   = self._ask_ip()
            server_port = SERVER_PORT

        if not server_ip:
            self._set_status("Not connected.")
            return

        try:
            self._set_status(f"Connecting to {server_ip}...")
            self.tcp_sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            self.tcp_sock.connect((server_ip, server_port))
        except Exception as e:
            self._set_status("Connection failed.")
            self._append(f"[error] could not connect: {e}\n", "error")
            return

        # Start receiving messages in the background
        threading.Thread(target=self._receive_loop, daemon=True).start()

        # Small delay to let the welcome ACK arrive before we send JOIN
        time.sleep(0.5)

        self._join_room("general")

        # Print the command list after startup messages have appeared
        self.root.after(700, self._print_help)

    def _ask_ip(self):
        """
        Popup dialog asking the user to type a server IP.
        Uses threading.Event so the background thread can wait
        for the main thread to show the dialog and get a result.
        """
        result = [None]
        done   = threading.Event()

        def show():
            ip = askstring("Server Not Found", "Enter server IP address:")
            result[0] = ip
            done.set()   # Signal that we have the answer

        self.root.after(0, show)   # Run on the main thread
        done.wait()                # Wait here until the dialog closes
        return result[0]

    # ─── Receive Loop ─────────────────────────────────────

    def _receive_loop(self):
        """
        Runs in a background thread.
        Reads data from the server and processes each complete message.
        TCP can deliver data in chunks, so read_lines waits for the \n
        which marks the end of one complete JSON message.
        """
        try:
            for line in read_lines(self.tcp_sock):
                if not line.strip():
                    continue
                try:
                    msg = json.loads(line)
                    # Tkinter widgets must only be updated from the main thread.
                    # root.after(0, fn) schedules fn to run on the main thread.
                    # lambda m=msg captures the current value of msg in the loop.
                    self.root.after(0, lambda m=msg: self._handle(m))
                except json.JSONDecodeError:
                    pass
            self._append("[!] disconnected from server.\n", "error")
            self._set_status("Disconnected.")
        except Exception:
            pass   # The socket or the window was closed

    def _handle(self, msg):
        """
        Called on the main thread for every incoming message.
        Decides what to display or update based on the message type.
        """
        t       = msg.get("type")
        sender  = msg.get("sender", "?")
        payload = msg.get("payload", "")

        if t == "ACK" and sender == "server" and isinstance(payload, dict):
            # Server welcome message — gives us our device ID
            self.device_id = payload.get("device_id")
            self._set_status(f"Connected   |   Your ID: {self.device_id}")
            self._append(f"[connected] your device ID is: {self.device_id}\n", "system")

        elif t == "DEVICE_LIST":
            # Server sends the full device list whenever someone connects/disconnects
            # We clear the listbox and rebuild it from scratch
            self.device_listbox.delete(0, tk.END)
            for did in payload:
                self.device_listbox.insert(tk.END, did)

        elif t == "ROOM_LIST":
            # Server sends the full room list whenever someone joins a room
            # Only add rooms not already shown
            existing = self.room_listbox.get(0, tk.END)
            for r in payload:
                if r not in existing:
                    self.room_listbox.insert(tk.END, r)

        elif t == "ROOM":
            self._append(f"[room] {sender}: {payload}\n", "room")

        elif t == "BROADCAST":
            self._append(f"[broadcast] {sender}: {payload}\n", "broadcast")

        elif t == "DIRECT":
            self._append(f"[direct] {sender} → you: {payload}\n", "direct")

        elif t == "FILE_HEADER":
            filename = payload.get("filename", "file")
            size     = payload.get("size", 0)
            data     = payload.get("data")
            self._append(f"[file] incoming from {sender}: {filename} ({size} bytes)\n", "file")
            if data is not None:
                try:
                    path = save_received(data, filename)
                    self._append(f"[file] saved to: {path}\n", "file")
                except (OSError, ValueError, TypeError) as e:
                    self._append(f"[error] could not save the file: {e}\n", "error")

        elif t == "ERROR":
            self._append(f"[error] {payload}\n", "error")

    # ─── Sending ──────────────────────────────────────────

    def _on_send(self):
        """
        Called when the user presses Enter or clicks Send.
        Parses the input and sends the correct message type.
        Also echoes the sent message into the local feed (green)
        so the sender can see their own output.
        """
        if not self.tcp_sock:
            return

        text = self.input_field.get().strip()
        self.input_field.delete(0, tk.END)
        if not text:
            return

        if text.startswith("/broadcast "):
            msg = text[11:].strip()
            send_msg(self.tcp_sock, {
                "type": "BROADCAST", "sender": self.device_id,
                "room": None, "target": None, "payload": msg
            })
            self._append(f"[broadcast] you: {msg}\n", "sent")

        elif text.startswith("/direct "):
            parts = text[8:].split(" ", 1)
            if len(parts) == 2:
                target, msg = parts
                send_msg(self.tcp_sock, {
                    "type": "DIRECT", "sender": self.device_id,
                    "room": None, "target": target, "payload": msg
                })
                self._append(f"[direct] you → {target}: {msg}\n", "sent")
            else:
                self._append("[!] usage: /direct <device_id> <message>\n", "error")

        elif text.startswith("/join "):
            room = text[6:].strip()
            self._join_room(room)
            self.room_entry.delete(0, tk.END)
            self.room_entry.insert(0, room)

        elif text == "/leave":
            self._leave_room()

        elif text == "/help":
            self._print_help()

        else:
            # No command — send as a plain room message
            send_msg(self.tcp_sock, {
                "type": "ROOM", "sender": self.device_id,
                "room": self.current_room, "target": None, "payload": text
            })
            self._append(f"[room] you: {text}\n", "sent")

    def _on_join(self):
        """Called when the Join button is clicked."""
        room = self.room_entry.get().strip()
        if room:
            self._join_room(room)

    def _on_room_click(self, event):
        """Called when the user double-clicks a room in the ROOMS list."""
        sel = self.room_listbox.curselection()
        if sel:
            room = self.room_listbox.get(sel[0]).strip()
            self._join_room(room)
            self.room_entry.delete(0, tk.END)
            self.room_entry.insert(0, room)

    def _join_room(self, room_name):
        """
        Leave the current room first, then join the new one.
        This ensures we are only ever in one room at a time,
        so we don't receive messages from rooms we've moved on from.
        """
        # Leave the current room before joining a new one
        if self.tcp_sock and self.current_room and self.current_room != room_name:
            send_msg(self.tcp_sock, {
                "type": "LEAVE", "sender": self.device_id,
                "room": self.current_room, "target": None, "payload": None
            })
            self._append(f"[left room: {self.current_room}]\n", "system")

        self.current_room = room_name
        self.room_label.config(text=f"Room: {room_name}")

        if self.tcp_sock:
            send_msg(self.tcp_sock, {
                "type": "JOIN", "sender": self.device_id,
                "room": room_name, "target": None, "payload": None
            })
        self._append(f"[joined room: {room_name}]\n", "system")

    def _leave_room(self):
        """Leave the current room."""
        if self.tcp_sock:
            send_msg(self.tcp_sock, {
                "type": "LEAVE", "sender": self.device_id,
                "room": self.current_room, "target": None, "payload": None
            })
        self._append(f"[left room: {self.current_room}]\n", "system")

    # ─── File Sending ─────────────────────────────────────

    def _on_file_button(self):
        """Opens a file picker and asks for a target device ID, then sends."""
        if not self.tcp_sock:
            messagebox.showwarning("Not Connected", "You are not connected to a server.")
            return

        filepath = filedialog.askopenfilename(title="Choose a file to send")
        if not filepath:
            return

        target = askstring("Send File", "Enter the target device ID:")
        if not target:
            return

        # Run in a background thread so the GUI doesn't freeze
        threading.Thread(
            target=self._send_file,
            args=(target.strip(), filepath),
            daemon=True
        ).start()

    def _send_file(self, target_id, filepath):
        """
        Reads the file, encodes it as base64, and sends it as one JSON message.
        base64 converts raw binary bytes into plain ASCII text so it can
        travel safely inside our newline-delimited JSON protocol.
        """
        filename = os.path.basename(filepath)
        filesize = os.path.getsize(filepath)

        self.root.after(0, lambda: self._append(
            f"[file] sending {filename} ({filesize} bytes) → {target_id}...\n", "file"
        ))

        with open(filepath, "rb") as f:
            raw = f.read()

        encoded = base64.b64encode(raw).decode("utf-8")

        sent = send_msg(self.tcp_sock, {
            "type": "FILE_HEADER", "sender": self.device_id,
            "room": None, "target": target_id,
            "payload": {"filename": filename, "size": filesize, "data": encoded}
        })

        result = (f"[file] uploaded {filename} for {target_id}\n" if sent
                  else f"[error] could not send {filename}\n")
        self.root.after(0, lambda: self._append(result, "file" if sent else "error"))

    # ─── Helpers ──────────────────────────────────────────

    def _append(self, text, tag="system"):
        """
        Add a line of text to the message feed.
        We briefly enable the widget, insert text, then lock it again.
        state=NORMAL allows edits, state=DISABLED blocks them.
        """
        self.message_area.config(state=tk.NORMAL)
        self.message_area.insert(tk.END, text, tag)
        self.message_area.see(tk.END)              # Auto-scroll to the bottom
        self.message_area.config(state=tk.DISABLED)

    def _set_status(self, text):
        """Update the info bar status label. Safe to call from any thread."""
        self.root.after(0, lambda: self.status_label.config(text=text))

    def _print_help(self):
        """Print the list of available commands to the message feed."""
        self._append(
            "\n--- Commands ---\n"
            "  /broadcast <msg>        send to all devices\n"
            "  /direct <id> <msg>      send to one device by ID\n"
            "  /join <room>            join a room (auto-leaves current)\n"
            "  /leave                  leave current room\n"
            "  /help                   show this again\n"
            "  (just type anything)    sends to current room\n"
            "Tip: double-click a room in the list to join it\n"
            "----------------\n\n",
            "system"
        )


# ─── Entry Point ──────────────────────────────────────────

def main():
    root = tk.Tk()
    app  = LynkApp(root, local="--local" in sys.argv)
    root.mainloop()   # Tkinter takes over — runs until the window is closed

if __name__ == "__main__":
    main()