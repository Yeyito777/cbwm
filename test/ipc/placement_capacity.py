#!/usr/bin/env python3
import argparse
import json
import socket


def call(path, method, **params):
    payload = json.dumps({"id": 1, "method": method, **params}, separators=(",", ":")).encode() + b"\n"
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
        sock.settimeout(3)
        sock.connect(path)
        sock.sendall(payload)
        data = b""
        while b"\n" not in data:
            chunk = sock.recv(65536)
            if not chunk:
                break
            data += chunk
    return json.loads(data.split(b"\n", 1)[0])


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--socket", required=True)
    args = parser.parse_args()
    tokens = []
    try:
        for index in range(64):
            response = call(
                args.socket,
                "placement/prepare",
                monitor=0,
                index=0,
                lifecycle="keep",
                timeoutMs=60000,
                label=f"capacity-{index}",
                follow=False,
            )
            assert response["ok"], response
            tokens.append(response["result"]["placementToken"])
        assert len(tokens) == len(set(tokens))
        full = call(args.socket, "placement/prepare", monitor=0, index=0, lifecycle="keep", timeoutMs=60000)
        assert not full["ok"] and full["errorCode"] == "placement_capacity", full
        assert call(args.socket, "placement/cancel", placementToken=tokens.pop())["ok"]
        replacement = call(args.socket, "placement/prepare", monitor=0, index=0, lifecycle="keep", timeoutMs=60000)
        assert replacement["ok"], replacement
        tokens.append(replacement["result"]["placementToken"])
        print("placement capacity/token integration passed")
    finally:
        for token in tokens:
            call(args.socket, "placement/cancel", placementToken=token)


if __name__ == "__main__":
    main()
