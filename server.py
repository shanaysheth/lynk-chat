# server.py
# This is the central relay server for Lynk.
# It accepts multiple client connections using threads,
# routes messages based on their TYPE, and broadcasts
# its presence on the local network using UDP.

import socket      # For creating TCP and UDP network connections
import threading   # For handling multiple clients at the same time
import json        # For encoding/decoding messages as JSON
import hashlib     # For generating unique device IDs
import time        # For timestamps and sleep
import sys         # For command line options

from common import (LOCALHOST, SERVER_PORT, UDP_PORT, read_lines,
                    send_msg)

# ─── Configuration ────────────────────────────────────────

HOST = "0.0.0.0"   # Listen on all available network interfaces
PORT = SERVER_PORT  # TCP port clients connect to

# ─── Shared State ─────────────────────────────────────────
# These three dictionaries store the live state of the server.
# They are shared across all threads, so we use a lock
# to prevent two threads from modifying them at the same time.

devices = {}   # Maps device_id -> socket (every connected client)
rooms   = {}   # Maps room_name -> [device_id, ...] (who is in each room)
names   = {}   # Maps device_id -> display name (human readable label)

# A lock ensures only one thread modifies shared data at a time
lock = threading.Lock()

# ─── Utility Functions ────────────────────────────────────

def generate_id(addr):
    """
    Create a short unique ID for a client based on their
    IP address, port, and the current time.
    We use MD5 just as a hashing tool (not for security).
    We take only the first 8 characters to keep it short.
    """
    raw = f"{addr[0]}:{addr[1]}:{time.time()}"
    return hashlib.md5(raw.encode()).hexdigest()[:8]


def get_local_ip():
    """
    Find the server's local IP address on the network.
    We do this by briefly connecting to an external address (Google DNS).
    We never actually send data — we just use the socket to ask
    the OS which local IP it would use for that route.
    """
    temp_sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        temp_sock.connect(("8.8.8.8", 80))
        return temp_sock.getsockname()[0]
    finally:
        temp_sock.close()


def broadcast_device_list():
    """
    Send the current list of connected device IDs to every client.
    Called whenever someone connects or disconnects so all clients
    can keep their device panel up to date.
    """
    with lock:
        device_ids  = list(devices.keys())    # All current device IDs
        all_sockets = list(devices.values())  # All current sockets

    msg = {
        "type":    "DEVICE_LIST",
        "sender":  "server",
        "room":    None,
        "target":  None,
        "payload": device_ids                 # Send the full list
    }
    for sock in all_sockets:
        send_msg(sock, msg)


def broadcast_room_list():
    """
    Send the current list of known room names to every client.
    Called whenever someone joins a room so all clients can
    see available rooms in their panel.
    """
    with lock:
        room_names  = list(rooms.keys())      # All current room names
        all_sockets = list(devices.values())  # All current sockets

    msg = {
        "type":    "ROOM_LIST",
        "sender":  "server",
        "room":    None,
        "target":  None,
        "payload": room_names                 # Send the full list
    }
    for sock in all_sockets:
        send_msg(sock, msg)


# ─── Message Routing ──────────────────────────────────────

def route(msg, sender_id):
    """
    Read the TYPE field of a message and deliver it correctly:
      - BROADCAST: send to every connected device
      - ROOM:      send to everyone in the specified room
      - DIRECT:    send to one specific device
      - JOIN:      add the sender to a room
      - LEAVE:     remove the sender from a room
      - FILE_HEADER: forward a file transfer announcement
    """

    message_type = msg.get("type")

    if message_type == "BROADCAST":
        # Send to every device except the sender
        with lock:
            target_sockets = [
                sock for did, sock in devices.items()
                if did != sender_id
            ]
        for sock in target_sockets:
            send_msg(sock, msg)

    elif message_type == "ROOM":
        room_name = msg.get("room")
        with lock:
            members = rooms.get(room_name, [])

            # Only deliver if the sender is actually in the room
            # This prevents a client who left from still sending to the room
            if sender_id not in members:
                return

            # Build list of sockets, excluding the sender
            target_sockets = [
                devices[did] for did in members
                if did != sender_id and did in devices
            ]
        for sock in target_sockets:
            send_msg(sock, msg)

    elif message_type == "DIRECT":
        target_id = msg.get("target")
        with lock:
            target_sock = devices.get(target_id)  # Look up the target's socket

        if target_sock:
            send_msg(target_sock, msg)
        else:
            # Target not found — send an error back to the sender
            with lock:
                sender_sock = devices.get(sender_id)
            if sender_sock:
                send_msg(sender_sock, {
                    "type": "ERROR",
                    "sender": "server",
                    "room": None,
                    "target": sender_id,
                    "payload": f"Device '{target_id}' not found."
                })

    elif message_type == "JOIN":
        room_name = msg.get("room")
        with lock:
            if room_name not in rooms:
                rooms[room_name] = []   # Create the room if it doesn't exist
            if sender_id not in rooms[room_name]:
                rooms[room_name].append(sender_id)  # Add client to the room

        print(f"[+] {names.get(sender_id)} joined room '{room_name}'")

        # Tell every client the updated room list
        broadcast_room_list()

        # Notify existing members that someone joined
        join_notice = {
            "type": "ROOM",
            "sender": "server",
            "room": room_name,
            "target": None,
            "payload": f"{names.get(sender_id)} joined the room."
        }
        with lock:
            members = rooms.get(room_name, [])
            target_sockets = [
                devices[did] for did in members
                if did != sender_id and did in devices
            ]
        for sock in target_sockets:
            send_msg(sock, join_notice)

    elif message_type == "LEAVE":
        room_name = msg.get("room")
        with lock:
            if room_name in rooms and sender_id in rooms[room_name]:
                rooms[room_name].remove(sender_id)  # Remove client from room
        print(f"[-] {names.get(sender_id)} left room '{room_name}'")

    elif message_type == "FILE_HEADER":
        # Forward the file announcement to the target device or room
        target_id = msg.get("target")
        room_name = msg.get("room")

        if target_id:
            with lock:
                target_sock = devices.get(target_id)
                sender_sock = devices.get(sender_id)
            if not (target_sock and send_msg(target_sock, msg)) and sender_sock:
                payload = msg.get("payload")
                filename = payload.get("filename") if isinstance(payload, dict) else None
                send_msg(sender_sock, {
                    "type": "ERROR",
                    "sender": "server",
                    "room": None,
                    "target": sender_id,
                    "payload": f"File '{filename}' was not delivered: "
                               f"device '{target_id}' not found."
                })
        elif room_name:
            with lock:
                members = rooms.get(room_name, [])
                target_sockets = [
                    devices[did] for did in members
                    if did != sender_id and did in devices
                ]
            for sock in target_sockets:
                send_msg(sock, msg)

# ─── Client Handler ───────────────────────────────────────

def handle_client(conn, addr):
    """
    This function runs in its own thread for each connected client.
    It assigns the client a device_id, sends them a welcome message,
    then loops forever reading incoming messages and routing them.
    """

    # Generate a unique ID for this client
    device_id = generate_id(addr)

    # Register client in shared state
    with lock:
        devices[device_id] = conn
        names[device_id] = f"device-{device_id}"

    print(f"[+] {names[device_id]} connected from {addr}")

    # Tell every client (including the new one) the updated device list
    broadcast_device_list()

    # Send the client their assigned device_id
    send_msg(conn, {
        "type": "ACK",
        "sender": "server",
        "room": None,
        "target": device_id,
        "payload": {
            "device_id": device_id,
            "message": "Welcome to Lynk"
        }
    })

    try:
        # One complete message at a time, until the client disconnects
        for line in read_lines(conn):
            if not line.strip():
                continue  # Skip empty lines

            try:
                msg = json.loads(line)  # Parse JSON string into dict
                if not isinstance(msg, dict):
                    print(f"  [!] Not a message from {device_id}")
                    continue
                # The connection decides who sent it, not the message
                msg["sender"] = device_id
                print(f"  [{names[device_id]}] {msg.get('type')} -> {str(msg.get('payload', ''))[:60]}")
                route(msg, device_id)   # Route the message
            except json.JSONDecodeError:
                print(f"  [!] Bad JSON from {device_id}: {line}")

    except ConnectionResetError:
        pass  # Client disconnected abruptly — that's okay

    finally:
        # Always clean up when a client disconnects
        with lock:
            for member_list in rooms.values():
                if device_id in member_list:
                    member_list.remove(device_id)
            devices.pop(device_id, None)
            names.pop(device_id, None)

        print(f"[-] {device_id} disconnected")
        conn.close()

        # Tell remaining clients the updated device list
        broadcast_device_list()

# ─── UDP Discovery Beacon ─────────────────────────────────

def udp_beacon():
    """
    Broadcasts the server's IP and port over UDP every 2 seconds.
    Clients listen for this beacon on startup so they can
    auto-connect without the user needing to type an IP address.
    This uses UDP broadcast — one packet reaches all devices on the LAN.
    """
    # Create a UDP socket (not TCP — UDP is fire-and-forget, perfect for beacons)
    beacon_sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)

    # SO_BROADCAST allows us to send to the broadcast address
    beacon_sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)

    local_ip = get_local_ip()

    # Build the beacon message once — we'll reuse it every 2 seconds
    beacon_msg = json.dumps({
        "type": "DISCOVER",
        "sender": "server",
        "room": None,
        "target": None,
        "payload": {"ip": local_ip, "port": PORT}
    }).encode()

    print(f"[Lynk] UDP beacon active — broadcasting {local_ip}:{PORT}")

    while True:
        # Send to 255.255.255.255 — this reaches all devices on the LAN
        beacon_sock.sendto(beacon_msg, ("<broadcast>", UDP_PORT))
        time.sleep(2)  # Wait 2 seconds before broadcasting again

# ─── Entry Point ──────────────────────────────────────────

def start_server(local=False):
    """
    Run the server. With local=True it accepts connections from this
    computer only and does not announce itself on the network.
    """
    # A chat message the console cannot display must not drop the sender
    if sys.stdout:
        sys.stdout.reconfigure(errors="replace")

    host = LOCALHOST if local else HOST

    # Start the UDP beacon in a background daemon thread
    # (daemon=True means it stops automatically when the main program exits)
    if not local:
        threading.Thread(target=udp_beacon, daemon=True).start()

    # Create the main TCP server socket
    server_sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)

    # SO_REUSEADDR lets us restart the server quickly without
    # waiting for the OS to release the port
    server_sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)

    server_sock.bind((host, PORT))   # Bind to our host and port
    server_sock.listen()             # Start listening for connections
    print(f"[Lynk] Server listening on {host}:{PORT}", flush=True)

    while True:
        # Block here until a new client connects
        conn, addr = server_sock.accept()

        # Spawn a new thread for this client so we don't block other connections
        client_thread = threading.Thread(
            target=handle_client,
            args=(conn, addr),
            daemon=True
        )
        client_thread.start()

if __name__ == "__main__":
    start_server(local="--local" in sys.argv)