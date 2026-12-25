# test.py
# This script automatically tests every major feature of Lynk.
# It starts a server on this computer only, connects two clients,
# runs through each delivery mode, and reports pass/fail for each test.
# Run this with: python test.py

import socket
import threading
import json
import time
import subprocess
import sys
import os

from common import SERVER_PORT, send_msg

# ─── Configuration ────────────────────────────────────────

HOST = "127.0.0.1"  # We test locally
PORT = SERVER_PORT
BUFFER_SIZE = 4096

# ─── Helpers ──────────────────────────────────────────────

# Text received but not yet read, kept separately for each socket
buffers = {}

def recv_msg(sock, timeout=3):
    """
    Wait up to 'timeout' seconds for the next chat message.
    Device and room list updates are skipped.
    Returns the parsed message dict, or None if nothing arrives.
    """
    sock.settimeout(timeout)
    try:
        while True:
            while "\n" in buffers.get(sock, ""):
                line, buffers[sock] = buffers[sock].split("\n", 1)
                msg = json.loads(line)
                if msg.get("type") not in ("DEVICE_LIST", "ROOM_LIST"):
                    return msg
            data = sock.recv(BUFFER_SIZE).decode()
            if not data:
                return None
            buffers[sock] = buffers.get(sock, "") + data
    except (socket.timeout, json.JSONDecodeError):
        return None

def connect_client():
    """
    Create a raw TCP socket connection to the server.
    Returns the socket and the device_id assigned by the server.
    """
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.connect((HOST, PORT))

    # The server sends a welcome ACK with our device_id
    welcome = recv_msg(sock)
    device_id = welcome["payload"]["device_id"]
    return sock, device_id

def join_room(sock, device_id, room):
    """Send a JOIN message for the given room."""
    send_msg(sock, {
        "type": "JOIN",
        "sender": device_id,
        "room": room,
        "target": None,
        "payload": None
    })
    time.sleep(0.2)  # Give server time to process

def drain(sock):
    """
    Read and discard any pending messages on the socket.
    Useful for clearing join notifications before a test.
    """
    sock.settimeout(0.3)
    try:
        while True:
            data = sock.recv(BUFFER_SIZE)
            if not data:
                break
    except socket.timeout:
        pass
    buffers.pop(sock, None)
    sock.settimeout(None)

# ─── Test Runner ──────────────────────────────────────────

passed = 0
failed = 0

def test(name, result, expected_fragment=None, actual=None):
    """
    Print a pass/fail result for a test.
    'result' is True/False, or we check if expected_fragment
    appears in the actual message payload.
    """
    global passed, failed
    if expected_fragment and actual:
        result = expected_fragment in str(actual.get("payload", ""))
    if result:
        print(f"  PASS  {name}")
        passed += 1
    else:
        print(f"  FAIL  {name}  (got: {actual})")
        failed += 1

# ─── Tests ────────────────────────────────────────────────

def run_tests():
    print("\n========================================")
    print("  Lynk Test Suite")
    print("========================================\n")

    # ── Test 1: Basic Connection ──────────────────────────
    print("[ Connection ]")
    try:
        sock_a, id_a = connect_client()
        test("Client A connects and gets device_id", bool(id_a))
    except Exception as e:
        test("Client A connects and gets device_id", False)
        print(f"  Cannot connect to server: {e}")
        return

    sock_b, id_b = connect_client()
    test("Client B connects and gets device_id", bool(id_b))
    test("Client A and B have different IDs", id_a != id_b)

    # ── Test 2: Room Join ─────────────────────────────────
    print("\n[ Room Join ]")
    join_room(sock_a, id_a, "test-room")
    join_room(sock_b, id_b, "test-room")

    # Client A should receive a join notification when B joins
    drain(sock_a)  # clear the first join notice
    # Re-join B so A gets the notice fresh
    send_msg(sock_b, {
        "type": "JOIN", "sender": id_b,
        "room": "test-room", "target": None, "payload": None
    })
    notice = recv_msg(sock_a, timeout=2)
    test("Join notification received by room member",
         result=notice is not None
         and notice.get("type") == "ROOM"
         and notice.get("sender") == "server"
         and notice.get("room") == "test-room"
         and "joined the room" in str(notice.get("payload")),
         actual=notice)

    # ── Test 3: Room Messaging ────────────────────────────
    print("\n[ Room Messaging ]")
    drain(sock_b)

    send_msg(sock_a, {
        "type": "ROOM",
        "sender": id_a,
        "room": "test-room",
        "target": None,
        "payload": "hello from A"
    })
    msg = recv_msg(sock_b, timeout=3)
    test("Room message delivered to other member", "hello from A", actual=msg)
    test("Room message has correct sender", result=msg is not None and msg.get("sender") == id_a)

    # ── Test 4: Broadcast ─────────────────────────────────
    print("\n[ Broadcast ]")
    drain(sock_b)

    send_msg(sock_a, {
        "type": "BROADCAST",
        "sender": id_a,
        "room": None,
        "target": None,
        "payload": "broadcast test"
    })
    msg = recv_msg(sock_b, timeout=3)
    test("Broadcast received by other client", "broadcast test", actual=msg)

    # ── Test 5: Direct Message ────────────────────────────
    print("\n[ Direct Message ]")
    drain(sock_b)

    send_msg(sock_a, {
        "type": "DIRECT",
        "sender": id_a,
        "room": None,
        "target": id_b,
        "payload": "direct to B"
    })
    msg = recv_msg(sock_b, timeout=3)
    test("Direct message received by target", "direct to B", actual=msg)
    test("Direct message has correct target", result=msg is not None and msg.get("target") == id_b)

    # ── Test 6: Direct to unknown device ─────────────────
    print("\n[ Error Handling ]")
    drain(sock_a)

    send_msg(sock_a, {
        "type": "DIRECT",
        "sender": id_a,
        "room": None,
        "target": "nonexistent",
        "payload": "this should fail"
    })
    msg = recv_msg(sock_a, timeout=3)
    test("Server returns ERROR for unknown target", result=msg is not None and msg.get("type") == "ERROR")

    # ── Test 7: File Header ───────────────────────────────
    print("\n[ File Transfer ]")
    drain(sock_b)

    send_msg(sock_a, {
        "type": "FILE_HEADER",
        "sender": id_a,
        "room": None,
        "target": id_b,
        "payload": {"filename": "test.txt", "size": 1234}
    })
    msg = recv_msg(sock_b, timeout=3)
    test("FILE_HEADER delivered to target", result=msg is not None and msg.get("type") == "FILE_HEADER")

    # ── Test 8: Leave Room ────────────────────────────────
    print("\n[ Leave Room ]")
    send_msg(sock_a, {
        "type": "LEAVE",
        "sender": id_a,
        "room": "test-room",
        "target": None,
        "payload": None
    })
    time.sleep(0.3)

    drain(sock_b)
    # A has left — message from A to room should NOT reach B
    send_msg(sock_a, {
        "type": "ROOM",
        "sender": id_a,
        "room": "test-room",
        "target": None,
        "payload": "should not arrive"
    })
    msg = recv_msg(sock_b, timeout=1.5)
    test("Left client no longer delivers to room", result=msg is None)

    # ── Summary ───────────────────────────────────────────
    sock_a.close()
    sock_b.close()

    print("\n========================================")
    print(f"  Results: {passed} passed, {failed} failed")
    print("========================================\n")

def main():
    # Refuse to test whatever else might be listening on the port
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        if probe.connect_ex((HOST, PORT)) == 0:
            print(f"Port {PORT} is already in use. Stop that server first.")
            return 1

    folder = os.path.dirname(os.path.abspath(__file__))
    server = subprocess.Popen(
        [sys.executable, "-u", os.path.join(folder, "server.py"), "--local"],
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL
    )
    try:
        server.stdout.readline()   # Printed once the server is listening
        # Keep reading the server's log so it never blocks on a full pipe
        threading.Thread(target=server.stdout.read, daemon=True).start()
        run_tests()
    finally:
        server.kill()
        server.wait()
    return 1 if failed else 0

if __name__ == "__main__":
    sys.exit(main())
