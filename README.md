# Lynk

Text and file sharing between computers on the same network, written in Python with only the standard library. A central server relays messages between clients, which can be a Tkinter window or a terminal.

![Two Lynk windows exchanging messages and a file](docs/screenshot.png)

*Two clients on one computer, with made-up messages. Devices are identified by the ID the server gives them.*

## Problem

Moving a snippet of text or a small file to a computer in the same room often means emailing it to yourself or using a cloud service. Lynk sends it over the local network instead.

## What it does

- Sends text to a room, to one device, or to everyone.
- Sends a file to one device, which saves it automatically.
- Finds the server on the network by itself, using a UDP broadcast.
- Shows the connected devices and the rooms (window client).

## How it works

```mermaid
flowchart LR
    A["Client<br>window or terminal"] <-->|"JSON lines over TCP, port 9000"| S["server.py<br>one thread per client"]
    B["Client<br>window or terminal"] <--> S
    S -.->|"UDP beacon, port 55000"| A
    S -.-> B
```

- **Framing:** TCP delivers a stream of bytes, so each message is one line of JSON and the receiver waits for the whole line.
- **Identity:** the server sets each message's sender from the connection it arrived on.
- **Concurrency:** one lock protects the server's lists of devices and rooms, and one lock per connection stops simultaneous sends from mixing.
- **Received files:** the sender's filename is reduced to a safe name inside `files_received/`, and existing files are never overwritten.

The full message format is in [protocol.md](protocol.md).

## Tech stack

Python: `socket`, `threading`, `json`, `base64` and `tkinter`. There is nothing to install beyond Python itself.

## How to run

You need Python 3 with Tkinter (included in the python.org installers for Windows and macOS).

**To try it on one computer**, start the server and then two clients, each in its own terminal, from the project folder:

```
python server.py --local
```

```
python client_gui.py --local
```

```
python client_gui.py --local
```

With `--local`, the server accepts connections from this computer only and does not announce itself.

**On a trusted network**, run the same commands without `--local`, with the server on one computer and clients on the others. The server then listens on all network interfaces. Your firewall may ask you to allow Python.

For the terminal client, use `client.py` instead of `client_gui.py`.

| Terminal command | Action |
|------------------|--------|
| any text, or `/room <text>` | Send to the current room |
| `/broadcast <text>` | Send to everyone |
| `/direct <id> <text>` | Send to one device |
| `/sendfile <id> <path>` | Send a file to one device |
| `/join <room>`, `/leave` | Join or leave a room |
| `/quit` | Exit |

In the window client, use the **Join** and **Send File** buttons. The `/broadcast`, `/direct`, `/join`, `/leave` and `/help` commands also work in the message box.

## Tests

Stop any running Lynk server first.

```
python test.py
```

```
python -m unittest test_fixes
```

`test.py` runs 12 checks of connecting, rooms, broadcast, direct messages, errors and file announcements. `test_fixes.py` has 12 tests covering unsafe filenames, forged senders, two clients discovering at once, simultaneous sends, data arriving in pieces, files sent to a missing device, and a 5 MB file in both clients. All passed on Windows with Python 3.12, 3.13 and 3.14.

## File size

No limit is enforced. Times for one file between two terminal clients on one computer (one run each, Python 3.14 on Windows):

| File size | Time to arrive |
|-----------|----------------|
| 1 MB | 0.6 s |
| 5 MB | 0.5 s |
| 10 MB | 0.9 s |
| 20 MB | 1.5 s |
| 40 MB | 3.2 s |

Larger files have not been tried. The whole file is held in memory as one message, so very large files need a lot of memory. A real network will be slower than these times.

## Project structure

```
server.py       relay server and discovery beacon
client.py       terminal client
client_gui.py   Tkinter client
common.py       sending, receiving, discovery and saving files
protocol.md     message format
test.py         end-to-end message checks
test_fixes.py   safety, networking and file transfer tests
docs/           screenshot
```

## Limitations

**Use it only on a network where you trust everyone.**

- **No encryption.** Messages and files are sent as plain text.
- **No login or passwords.** Anyone who can reach the server can connect, see the device and room lists, join any room and message anyone.
- **Files are accepted automatically.** Any connected device can put a file in your download folder.
- **The server is not verified.** A client connects to the first beacon it hears, which another machine could fake.
- **No limits** on message size, message rate or number of connections.
- The server prints the start of each message to its console.
- Nothing is stored. Messages are not kept, and a client gets a new ID each time it connects.
- In the terminal client, `/join` does not leave earlier rooms, and their messages still appear without the room name.
- A message sent to a room you have left is dropped without a warning.
- There is no delivery receipt. A sender is told if the device ID does not exist, but not whether the recipient saved the file.
- There is no progress bar for file transfers.
- The server works out its own address from the computer's default network route, so discovery may fail on a network without one.
- Tested on one computer only. It has **not been tested across two machines**, or on macOS or Linux.

## Course context

Coursework for Web Systems Principles, improved after grading: safer handling of received files and sender IDs, faster file transfers, fixes to discovery and simultaneous sending, repaired and new tests, and updated documentation.

## Team

Built jointly by Shanay Sheth and Pranav.
