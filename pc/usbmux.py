"""Minimal usbmuxd client: opens TCP connections to ports on an iPhone over the USB cable.

usbmuxd is Apple's USB multiplexer. On Windows it is the "Apple Mobile Device Service" that comes
with Apple Devices or iTunes and listens on 127.0.0.1:27015; on macOS and Linux it is the
/var/run/usbmuxd socket. The iPhone side is a normal TCP server on the phone's loopback address.
"""
import os
import plistlib
import socket
import struct

_PLIST = 8
_VERSION = 1
_tag = 0


def _open(timeout):
    if os.name == "nt":
        return socket.create_connection(("127.0.0.1", 27015), timeout=timeout)
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(timeout)
    s.connect("/var/run/usbmuxd")
    return s


def _recv_exact(s, n):
    buf = b""
    while len(buf) < n:
        chunk = s.recv(n - len(buf))
        if not chunk:
            raise ConnectionError("usbmuxd closed the connection")
        buf += chunk
    return buf


def _request(s, msg):
    global _tag
    _tag += 1
    body = plistlib.dumps({"ClientVersionString": "orb", "ProgName": "orb", "kLibUSBMuxVersion": 3, **msg})
    s.sendall(struct.pack("<IIII", 16 + len(body), _VERSION, _PLIST, _tag) + body)
    length, _version, _kind, _rtag = struct.unpack("<IIII", _recv_exact(s, 16))
    return plistlib.loads(_recv_exact(s, length - 16))


def devices(timeout=1.0):
    """iPhones connected by USB: list of (device_id, serial). Empty when usbmuxd is not running."""
    try:
        s = _open(timeout)
    except OSError:
        return []
    try:
        r = _request(s, {"MessageType": "ListDevices"})
    except (OSError, ValueError, ConnectionError):
        return []
    finally:
        s.close()
    out = []
    for d in r.get("DeviceList", []):
        p = d.get("Properties", {})
        if p.get("ConnectionType", "USB") != "USB":
            continue
        out.append((d.get("DeviceID", p.get("DeviceID")), p.get("SerialNumber", "")))
    return out


def connect(device_id, port, timeout=3.0):
    """Opens a TCP connection to `port` on the iPhone; returns a plain socket."""
    s = _open(timeout)
    try:
        port_be = struct.unpack("<H", struct.pack(">H", port))[0]
        r = _request(s, {"MessageType": "Connect", "DeviceID": device_id, "PortNumber": port_be})
    except Exception:
        s.close()
        raise
    code = r.get("Number", -1)
    if code != 0:
        s.close()
        raise ConnectionRefusedError(f"usbmuxd connect to port {port} failed ({code})")
    s.settimeout(None)
    return s
