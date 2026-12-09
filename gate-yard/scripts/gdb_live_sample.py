#!/usr/bin/env python3
import argparse
import os
import pty
import signal
import socket
import subprocess
import threading
import time

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))


def wait_control_socket(path, timeout=10.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
                client.settimeout(0.5)
                client.connect(path)
                client.sendall(b"PING\n")
                if b"PONG" in client.recv(4096):
                    return True
        except OSError:
            time.sleep(0.2)
    return False


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--out-dir", required=True)
    parser.add_argument("--port", type=int, default=18086)
    parser.add_argument("--control-socket", required=True)
    parser.add_argument("--connections", type=int, default=64)
    parser.add_argument("--duration", type=int, default=75)
    parser.add_argument("--ratio-bp", type=int, default=1000)
    parser.add_argument("--samples", type=int, default=5)
    parser.add_argument("--first-delay", type=float, default=8.0)
    parser.add_argument("--gap", type=float, default=8.0)
    parser.add_argument("--bt-wait", type=float, default=6.0)
    parser.add_argument("--gdb-bin", default=os.environ.get("GDB_BIN", "/tmp/tools-test/root/usr/bin/gdb"))
    parser.add_argument("--server-bin", default=os.path.join(ROOT, "bin", "gate-server"))
    parser.add_argument("--client-bin", default=os.path.join(ROOT, "bin", "gate-client"))
    args = parser.parse_args()

    os.makedirs(args.out_dir, exist_ok=True)
    transcript_path = os.path.join(args.out_dir, "gdb-live-transcript.log")
    csv_path = os.path.join(args.out_dir, "client-requests.csv")
    summary_path = os.path.join(args.out_dir, "client-summary.json")

    env = os.environ.copy()
    tool_lib = "/tmp/tools-test/root/usr/lib/x86_64-linux-gnu"
    if os.path.isdir(tool_lib):
        env["LD_LIBRARY_PATH"] = tool_lib + ":" + env.get("LD_LIBRARY_PATH", "")

    master, slave = pty.openpty()
    transcript = open(transcript_path, "wb")

    def reader():
        while True:
            try:
                data = os.read(master, 65536)
            except OSError:
                break
            if not data:
                break
            transcript.write(data)
            transcript.flush()

    reader_thread = threading.Thread(target=reader, daemon=True)
    reader_thread.start()

    server_command = [
        args.gdb_bin, "-q", "-nx", "--args", args.server_bin,
        "--host", "127.0.0.1", "--port", str(args.port),
        "--workers", "64", "--query-us", "120", "--long-ms", "100",
        "--long-concurrency", "1", "--slow-log-ms", "20",
        "--control-socket", args.control_socket,
        "--log-file", os.path.join(args.out_dir, "gdb-observed-server.log"),
    ]
    gdb = subprocess.Popen(
        server_command, stdin=slave, stdout=slave, stderr=slave,
        cwd=ROOT, env=env, close_fds=True, start_new_session=True,
    )
    os.close(slave)

    def send(text):
        os.write(master, (text + "\n").encode("utf-8"))

    try:
        time.sleep(1.0)
        send("set pagination off")
        send("set confirm off")
        send("set print thread-events off")
        send("set height 0")
        send("run")
        if not wait_control_socket(args.control_socket):
            raise RuntimeError("observed server control socket did not become ready")

        client_command = [
            args.client_bin, "--port", str(args.port),
            "--connections", str(args.connections), "--duration", str(args.duration),
            "--seed", "20261209", "--long-ratio-bp", str(args.ratio_bp),
            "--csv", csv_path, "--summary", summary_path, "--label", "gdb-live",
        ]
        client_log = open(os.path.join(args.out_dir, "client-stdout.log"), "wb")
        client = subprocess.Popen(client_command, stdout=client_log,
                                  stderr=subprocess.STDOUT, cwd=ROOT)
        time.sleep(args.first_delay)

        for index in range(1, args.samples + 1):
            marker = f"===GDB_SAMPLE_{index:02d}_{time.strftime('%Y%m%dT%H%M%S')}==="
            try:
                os.kill(gdb.pid, signal.SIGINT)
            except ProcessLookupError:
                break
            time.sleep(1.0)
            send(f"printf \"\\n{marker}\\n\"")
            send("info threads")
            send("thread apply all bt")
            send(f"printf \"\\n===GDB_SAMPLE_{index:02d}_DONE===\\n\"")
            time.sleep(args.bt_wait)
            send("continue")
            print(f"collected GDB sample {index}/{args.samples} at {time.strftime('%T')}", flush=True)
            if index < args.samples:
                time.sleep(args.gap)

        try:
            client.wait(timeout=args.duration + 30)
        except subprocess.TimeoutExpired:
            client.kill()
            client.wait()
        client_log.close()

        send("quit")
        try:
            gdb.wait(timeout=8)
        except subprocess.TimeoutExpired:
            gdb.terminate()
            try:
                gdb.wait(timeout=3)
            except subprocess.TimeoutExpired:
                gdb.kill()
    finally:
        transcript.close()
        try:
            os.close(master)
        except OSError:
            pass

    index_path = os.path.join(args.out_dir, "gdb-path-index.txt")
    with open(index_path, "w", encoding="utf-8") as handle:
        for line in open(transcript_path, "r", encoding="utf-8", errors="replace"):
            if any(token in line for token in (
                "pthread_mutex_lock", "sem_wait", "process_one_request",
                "serve_connection", "worker_main", "gate_business_run_schedule",
                "__lll_lock_wait", "futex", "GDB_SAMPLE")):
                handle.write(line)
    print(f"GDB live evidence: {transcript_path}")
    print(f"Path index: {index_path}")


if __name__ == "__main__":
    main()
