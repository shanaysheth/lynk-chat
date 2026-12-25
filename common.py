# common.py
# Helpers shared by the Lynk server and both clients.

import base64
import json
import os
import re
import socket
import threading
import weakref

SERVER_PORT  = 9000               # TCP port the server listens on
UDP_PORT     = 55000              # UDP port used for discovery beacons
LOCALHOST    = "127.0.0.1"
DOWNLOAD_DIR = "files_received"   # Where clients save incoming files

# ─── Sending ──────────────────────────────────────────────

# One lock per socket, so two threads cannot interleave their messages
_send_locks  = weakref.WeakKeyDictionary()
_locks_guard = threading.Lock()


def send_msg(sock, msg: dict):
    """
    Send a dictionary as one line of JSON.
    The newline at the end tells the receiver where the message ends.
    Returns False if the message could not be sent.
    """
    try:
        data = (json.dumps(msg) + "\n").encode()
        with _locks_guard:
            lock = _send_locks.setdefault(sock, threading.Lock())
        with lock:
            sock.sendall(data)
        return True
    except Exception:
        return False


# ─── Receiving ────────────────────────────────────────────

def read_lines(sock):
    """
    Yield each complete line that arrives on a socket, until it closes.

    Pieces of an unfinished line are kept in a list and joined once, when
    its newline arrives. Only new data is searched, so a large message
    takes time in proportion to its size.
    """
    pieces = []
    while True:
        data = sock.recv(65536)
        if not data:
            return
        first, *rest = data.split(b"\n")
        pieces.append(first)
        if rest:
            yield b"".join(pieces).decode(errors="replace")
            for line in rest[:-1]:
                yield line.decode(errors="replace")
            pieces = [rest[-1]]


# ─── Discovery ────────────────────────────────────────────

def discover_server(timeout=5, bind_ip=""):
    """
    Listen for the server's UDP beacon.
    Returns (ip, port), or (None, None) if nothing usable is heard.

    The port is opened as reusable, so several clients on one computer
    can listen at the same time.
    """
    udp_sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        udp_sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        if hasattr(socket, "SO_REUSEPORT"):   # needed on macOS and BSD
            udp_sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)
        udp_sock.settimeout(timeout)
        udp_sock.bind((bind_ip, UDP_PORT))

        data, _ = udp_sock.recvfrom(1024)
        msg = json.loads(data.decode())
        if msg.get("type") == "DISCOVER":
            return msg["payload"]["ip"], msg["payload"]["port"]
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        pass   # Timed out, port unavailable, or not a Lynk beacon
    finally:
        udp_sock.close()
    return None, None


# ─── Received Files ───────────────────────────────────────

# Names Windows treats as devices, with or without an extension
_RESERVED = {"CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$"} | {
    prefix + digit for prefix in ("COM", "LPT") for digit in "123456789¹²³"
}


def safe_filename(name):
    """
    Reduce a filename chosen by another user to a plain name that is
    safe to create inside the download folder.
    """
    name = str(name or "").encode("utf-8", "replace").decode("utf-8")
    name = name.replace("\\", "/").split("/")[-1]           # drop any folders
    name = re.sub(r'[<>:"|?*\x00-\x1f]', "_", name)         # not allowed on Windows
    name = name.strip().rstrip(". ")                        # also removes "." and ".."
    stem, ext = os.path.splitext(name)
    name = stem[:60] + ext[:20]
    if name.split(".")[0].rstrip().upper() in _RESERVED:
        name = "_" + name
    return name or "received_file"


def save_received(encoded, filename, folder=DOWNLOAD_DIR):
    """
    Decode a base64 file and save it in the download folder.
    An existing file is never replaced: a number is added instead.
    Returns the path that was written.
    """
    data = base64.b64decode(encoded, validate=True)
    os.makedirs(folder, exist_ok=True)

    stem, ext = os.path.splitext(safe_filename(filename))
    number = 0
    while True:
        name = f"{stem} ({number}){ext}" if number else stem + ext
        path = os.path.join(folder, name)
        try:
            with open(path, "xb") as f:   # "x" fails if the file already exists
                f.write(data)
            return path
        except FileExistsError:
            number += 1
