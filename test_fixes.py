# test_fixes.py
# Tests for filenames, sender IDs, discovery, sending, receiving and file
# transfer. Everything stays on this computer. Run with:
#     python -m unittest test_fixes

import base64
import json
import os
import queue
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest

import common

HERE = os.path.dirname(os.path.abspath(__file__))
FIVE_MB = 5 * 1024 * 1024
ENV = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUNBUFFERED="1")


class Process:
    """One of the Lynk programs, run on this computer only."""

    def __init__(self, script, cwd=HERE):
        self.lines = []
        self.proc = subprocess.Popen(
            [sys.executable, os.path.join(HERE, script), "--local"], cwd=cwd, env=ENV,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self):
        for line in self.proc.stdout:
            self.lines.append(line.decode("utf-8", "replace").rstrip())

    def type(self, text):
        self.proc.stdin.write((text + "\n").encode("utf-8"))
        self.proc.stdin.flush()

    def wait_for(self, fragment, timeout=60):
        end = time.time() + timeout
        while time.time() < end:
            for line in list(self.lines):
                if fragment in line:
                    return line
            time.sleep(0.05)
        raise AssertionError(f"never saw {fragment!r}; last output: {self.lines[-5:]}")

    def stop(self):
        self.proc.kill()
        self.proc.wait()
        self.proc.stdin.close()
        self.proc.stdout.close()


def start_server(test):
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        if probe.connect_ex((common.LOCALHOST, common.SERVER_PORT)) == 0:
            test.fail("port 9000 is already in use; stop that server first")
    server = Process("server.py")
    test.addCleanup(server.stop)
    server.wait_for("listening")
    return server


class RawClient:
    """A bare socket client, so a test can send anything it likes."""

    def __init__(self, test):
        self.sock = socket.create_connection((common.LOCALHOST, common.SERVER_PORT), timeout=5)
        test.addCleanup(self.sock.close)
        self.reader = self.sock.makefile("r", encoding="utf-8")
        test.addCleanup(self.reader.close)
        self.id = self.next("ACK")["payload"]["device_id"]

    def next(self, kind):
        while True:
            msg = json.loads(self.reader.readline())
            if msg["type"] == kind:
                return msg


class SafeFilenameTests(unittest.TestCase):
    HOSTILE = [
        "../../escape.txt", "..\\..\\escape.txt", "/etc/passwd",
        "C:\\Windows\\win.ini", "C:escape.txt", "\\\\host\\share\\x.txt",
        "..", ".", "", None, "a/..", "notes.txt:hidden", "CON", "nul.txt",
        "COM1.log", "bad<>|?*.txt", "trailing. . ", "nul\x00byte", "x" * 400 + ".txt",
    ]

    def test_every_name_stays_inside_the_folder(self):
        with tempfile.TemporaryDirectory() as root:
            folder = os.path.join(root, "a", "b", "files_received")
            for name in self.HOSTILE:
                with self.subTest(name=name):
                    path = common.save_received("aGk=", name, folder)
                    self.assertEqual(os.path.dirname(os.path.realpath(path)),
                                     os.path.realpath(folder))
                    self.assertTrue(os.path.isfile(path))
            written = [os.path.join(d, f) for d, _, files in os.walk(root) for f in files]
            self.assertEqual(len(written), len(self.HOSTILE))
            self.assertTrue(all(os.path.dirname(p) == folder for p in written))

    def test_windows_style_paths_keep_only_the_last_part(self):
        self.assertEqual(common.safe_filename("..\\..\\Windows\\evil.dll"), "evil.dll")
        self.assertEqual(common.safe_filename("C:\\Users\\x\\report.pdf"), "report.pdf")
        self.assertEqual(common.safe_filename("nul.txt"), "_nul.txt")

    def test_existing_files_are_never_overwritten(self):
        with tempfile.TemporaryDirectory() as folder:
            paths = [common.save_received(base64.b64encode(text).decode(), "n.txt", folder)
                     for text in (b"first", b"second", b"third")]
            self.assertEqual([os.path.basename(p) for p in paths],
                             ["n.txt", "n (1).txt", "n (2).txt"])
            with open(paths[0], "rb") as f:
                self.assertEqual(f.read(), b"first")


class SenderTests(unittest.TestCase):
    def test_server_replaces_a_forged_sender(self):
        start_server(self)
        a, b = RawClient(self), RawClient(self)
        for claimed in (b.id, "server", None):
            common.send_msg(a.sock, {"type": "DIRECT", "sender": claimed,
                                     "target": b.id, "payload": "hi"})
            self.assertEqual(b.next("DIRECT")["sender"], a.id)

    def test_non_object_json_does_not_drop_the_connection(self):
        start_server(self)
        a, b = RawClient(self), RawClient(self)
        a.sock.sendall(b'5\n[1]\n"text"\n')
        common.send_msg(a.sock, {"type": "DIRECT", "target": b.id, "payload": "after"})
        self.assertEqual(b.next("DIRECT")["payload"], "after")


class DiscoveryTests(unittest.TestCase):
    def test_two_clients_can_listen_at_the_same_time(self):
        results, stop = queue.Queue(), threading.Event()
        listeners = [threading.Thread(
            target=lambda: results.put(common.discover_server(5, common.LOCALHOST)))
            for _ in range(2)]
        for listener in listeners:
            listener.start()
        time.sleep(0.5)   # both are now bound

        # A broadcast that never leaves this computer
        beacon = json.dumps({"type": "DISCOVER",
                             "payload": {"ip": "127.0.0.1", "port": 9000}}).encode()
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sender:
            sender.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
            sender.bind((common.LOCALHOST, 0))
            for _ in range(10):
                sender.sendto(beacon, ("127.255.255.255", common.UDP_PORT))
                if stop.wait(0.2) or results.qsize() == 2:
                    break
        for listener in listeners:
            listener.join(10)
        self.assertEqual([results.get_nowait(), results.get_nowait()],
                         [("127.0.0.1", 9000)] * 2)

    def test_unavailable_port_returns_nothing_instead_of_crashing(self):
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as holder:
            holder.bind((common.LOCALHOST, common.UDP_PORT))   # not reusable
            self.assertEqual(common.discover_server(1, common.LOCALHOST), (None, None))


class SimultaneousSendTests(unittest.TestCase):
    def test_messages_from_many_threads_do_not_mix(self):
        class SlowSocket:
            """Writes a few bytes at a time, giving other threads a chance to cut in."""
            def __init__(self):
                self.data = bytearray()

            def sendall(self, data):
                for i in range(0, len(data), 7):
                    self.data += data[i:i + 7]
                    time.sleep(0)

        sock = SlowSocket()
        threads = [threading.Thread(target=common.send_msg, args=(sock, {"n": n, "p": "x" * 500}))
                   for n in range(20)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        received = [json.loads(line) for line in sock.data.decode().splitlines()]
        self.assertEqual(sorted(m["n"] for m in received), list(range(20)))


class ReceiveTests(unittest.TestCase):
    def test_lines_are_rebuilt_however_the_data_is_split(self):
        class ChunkedSocket:
            def __init__(self, data, size):
                self.chunks = [data[i:i + size] for i in range(0, len(data), size)]

            def recv(self, _):
                return self.chunks.pop(0) if self.chunks else b""

        lines = ["first", "", "caf\u00e9 " + "x" * 300, "last"]
        data = "".join(line + "\n" for line in lines).encode() + b"unfinished"
        for size in (1, 2, 7, 64, len(data)):
            with self.subTest(size=size):
                self.assertEqual(list(common.read_lines(ChunkedSocket(data, size))), lines)


class MissingTargetTests(unittest.TestCase):
    def test_sender_is_told_a_file_was_not_delivered(self):
        start_server(self)
        with tempfile.TemporaryDirectory() as folder:
            client = Process("client.py", folder)
            try:
                client.wait_for("Your device ID:")
                with open(os.path.join(folder, "plan.txt"), "w") as f:
                    f.write("made up")
                client.type("/sendfile nobody plan.txt")
                line = client.wait_for("[ERROR]")
                self.assertIn("plan.txt", line)
                self.assertIn("not delivered", line)
            finally:
                client.stop()


class TerminalFileTests(unittest.TestCase):
    def test_5_mb_file_between_terminal_clients(self):
        start_server(self)
        with tempfile.TemporaryDirectory() as root:
            clients = {}
            for who in ("asha", "ben"):
                os.mkdir(os.path.join(root, who))
                clients[who] = Process("client.py", os.path.join(root, who))
            try:
                ben_id = clients["ben"].wait_for("Your device ID:").split()[-1]
                clients["asha"].wait_for("Your device ID:")
                data = os.urandom(FIVE_MB)
                source = os.path.join(root, "asha", "big file.bin")
                with open(source, "wb") as f:
                    f.write(data)
                started = time.time()
                for copy in ("big file.bin", "big file (1).bin"):
                    clients["asha"].type(f"/sendfile {ben_id} {source}")
                    clients["ben"].wait_for("Saved to: " + os.path.join("files_received", copy))
                    with open(os.path.join(root, "ben", "files_received", copy), "rb") as f:
                        self.assertEqual(f.read(), data)
                print(f"\nterminal: two 5 MB transfers in {time.time() - started:.1f}s")
            finally:
                for client in clients.values():
                    client.stop()


class WindowFileTests(unittest.TestCase):
    def test_5_mb_file_between_window_clients(self):
        try:
            import tkinter as tk
            root = tk.Tk()
        except Exception as e:
            self.skipTest(f"no window system: {e}")
        import client_gui

        self.addCleanup(root.destroy)
        root.withdraw()
        start_server(self)

        def run_until(done, timeout=60):
            end = time.time() + timeout

            def check():
                if done() or time.time() > end:
                    root.quit()
                else:
                    root.after(50, check)
            root.after(50, check)
            root.mainloop()
            self.assertTrue(done(), "timed out")

        apps = []
        for _ in range(2):
            window = tk.Toplevel(root)
            window.withdraw()
            apps.append(client_gui.LynkApp(window, local=True))
        asha, ben = apps
        feed = lambda app: app.message_area.get("1.0", "end")
        run_until(lambda: all(a.device_id and "Commands" in feed(a) for a in apps))

        old = os.getcwd()
        with tempfile.TemporaryDirectory() as folder:
            os.chdir(folder)
            try:
                data = os.urandom(FIVE_MB)
                with open("big.bin", "wb") as f:
                    f.write(data)
                started = time.time()
                threading.Thread(target=asha._send_file,
                                 args=(ben.device_id, os.path.abspath("big.bin")),
                                 daemon=True).start()
                run_until(lambda: "saved to" in feed(ben) and "uploaded big.bin" in feed(asha))
                print(f"\nwindow: one 5 MB transfer in {time.time() - started:.1f}s")
                with open(os.path.join("files_received", "big.bin"), "rb") as f:
                    self.assertEqual(f.read(), data)
            finally:
                os.chdir(old)
                for app in apps:
                    app.tcp_sock.shutdown(socket.SHUT_RDWR)
                    app.tcp_sock.close()


if __name__ == "__main__":
    unittest.main()
