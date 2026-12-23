#!/usr/bin/env python3
import argparse
import json
import socket
import time


def receive(sock):
    data = b""
    while b"\n" not in data:
        chunk = sock.recv(65536)
        if not chunk:
            break
        data += chunk
    if not data:
        raise AssertionError("empty IPC response")
    return json.loads(data.split(b"\n", 1)[0])


def raw(path, payload, *, shutdown=False):
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
        sock.settimeout(3)
        sock.connect(path)
        sock.sendall(payload)
        if shutdown:
            sock.shutdown(socket.SHUT_WR)
        return receive(sock)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--socket", required=True)
    args = parser.parse_args()
    path = args.socket

    result = raw(path, b'{"id":1,"nested":{"method":"bad"},"method":"hello"}\n')
    assert result["ok"] and result["result"]["name"] == "cbwm"

    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as fragmented:
        fragmented.settimeout(3)
        fragmented.connect(path)
        fragmented.sendall(b'{"id":2,"method":')
        time.sleep(0.1)
        fragmented.sendall(b'"hello"}\n')
        assert receive(fragmented)["ok"]

    slow = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    slow.connect(path)
    slow.sendall(b"{")
    assert raw(path, b'{"id":3,"method":"hello"}\n')["ok"]
    slow.close()

    assert raw(path, b'{"id":4,"method":}\n')["errorCode"] == "invalid_json"
    assert raw(path, b'{"id":5,"method":"hello"}\n', shutdown=True)["ok"]
    try:
        raw(path, b'{"id":5,"method":"hello"}', shutdown=True)
    except AssertionError:
        pass  # cut off: no answer
    assert raw(path, b"{" + b" " * 17000 + b"\n")["errorCode"] == "request_too_large"
    assert raw(path, b'{"id":6,"method":"hello"}\n')["ok"]
    print("IPC transport integration passed")


if __name__ == "__main__":
    main()
