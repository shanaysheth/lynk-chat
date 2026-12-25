# Lynk protocol

## Framing

Clients and server talk over TCP (port `9000`). Each message is one JSON object on one line, ending in `\n`.

```json
{"type": "ROOM", "sender": "1a2b3c4d", "room": "team-a", "target": null, "payload": "Hello"}
```

| Field | Meaning |
|-------|---------|
| `type` | Message type, listed below |
| `sender` | Device ID, or `"server"` for messages the server creates |
| `room` | Room name, or `null` |
| `target` | Device ID of the recipient, or `null` |
| `payload` | Depends on the type |

The server replaces `sender` in every message from a client with the ID of the connection it arrived on, so a client cannot speak as another device or as the server. Lines that are not JSON objects are ignored.

## Device ID

The server assigns it on connection: the first 8 hex characters of an MD5 hash of the client's address, port and the current time. It is only a label, not a secret, and lasts until the client disconnects.

## Client to server

| Type | Needs | What the server does |
|------|-------|----------------------|
| `JOIN` | `room` | Adds the sender to the room, creating it if needed. Sends `ROOM_LIST` to everyone and a notice to the other members |
| `LEAVE` | `room` | Removes the sender from the room |
| `ROOM` | `room`, `payload` | Forwards to the other members. Dropped silently if the sender is not in the room |
| `BROADCAST` | `payload` | Forwards to every other device |
| `DIRECT` | `target`, `payload` | Forwards to the target. Replies with `ERROR` if there is no such device |
| `FILE_HEADER` | `target` or `room`, `payload` | Forwards to the target, or to the other members of the room. Replies with `ERROR` if the target does not exist |

A client may be in several rooms at once.

## Server to client

| Type | `payload` | When |
|------|-----------|------|
| `DEVICE_LIST` | List of device IDs | A device connects or disconnects |
| `ACK` | `{"device_id": "...", "message": "Welcome to Lynk"}` | Once, after connecting (the first `DEVICE_LIST` arrives before it) |
| `ROOM_LIST` | List of room names | Any client joins a room |
| `ROOM` | Text such as `device-1a2b3c4d joined the room.` | Someone joins your room |
| `ERROR` | Text | The target of a `DIRECT` or `FILE_HEADER` was not found |

## File transfer

A file travels inside a single `FILE_HEADER` message, with its bytes encoded as base64:

```json
{"type": "FILE_HEADER", "sender": "1a2b3c4d", "room": null, "target": "5e6f7a8b",
 "payload": {"filename": "notes.txt", "size": 5, "data": "aGVsbG8="}}
```

The receiving client treats `filename` as untrusted. It keeps only the last part of any path, replaces characters that Windows does not allow, and saves into `files_received/` without overwriting: a second `notes.txt` becomes `notes (1).txt`.

## Discovery

Every 2 seconds the server sends this as a UDP broadcast on port `55000`:

```json
{"type": "DISCOVER", "sender": "server", "room": null, "target": null,
 "payload": {"ip": "192.168.x.x", "port": 9000}}
```

A client listens for up to 5 seconds and connects to the first beacon it hears. If it hears none, it asks for the server's IP address. A server started with `--local` sends no beacon.
