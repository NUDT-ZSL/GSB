#!/usr/bin/env python3
import socket
import sys


def main():
    if len(sys.argv) < 2:
        print("Usage: gatectl.py CONTROL_SOCKET [COMMAND]", file=sys.stderr)
        return 2
    socket_path = sys.argv[1]
    command = sys.argv[2] if len(sys.argv) > 2 else "STATUS"
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
        client.settimeout(5.0)
        client.connect(socket_path)
        client.sendall((command + "\n").encode("utf-8"))
        chunks = []
        while True:
            try:
                chunk = client.recv(4096)
            except socket.timeout:
                break
            if not chunk:
                break
            chunks.append(chunk)
            if b"\n" in b"".join(chunks):
                break
    sys.stdout.write(b"".join(chunks).decode("utf-8", errors="replace"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
