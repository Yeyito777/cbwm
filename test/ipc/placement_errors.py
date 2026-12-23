#!/usr/bin/env python3
import argparse
import json
import os
import socket
import subprocess
import time


def call(path, method, **params):
    body = json.dumps({"id": 1, "method": method, **params}, separators=(",", ":")).encode() + b"\n"
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
        sock.settimeout(3)
        sock.connect(path)
        sock.sendall(body)
        data = b""
        while b"\n" not in data:
            chunk = sock.recv(65536)
            if not chunk:
                break
            data += chunk
    return json.loads(data.split(b"\n", 1)[0])


def expect(path, code, **params):
    response = call(path, "placement/prepare", **params)
    assert not response["ok"] and response["errorCode"] == code, response


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--socket", required=True)
    parser.add_argument("--display", required=True)
    parser.add_argument("--client", required=True)
    args = parser.parse_args()
    env = os.environ.copy(); env["DISPLAY"] = args.display
    client = subprocess.Popen([args.client, "--title", "placement-error-occupant", "--seconds", "30"], env=env)
    try:
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            if call(args.socket, "clients/list")["result"]["clients"]:
                break
            time.sleep(0.05)

        base = {"monitor": 0, "index": 0, "lifecycle": "keep", "timeoutMs": 5000, "follow": False}
        expect(args.socket, "unknown_monitor", **{**base, "monitor": 99})
        expect(args.socket, "invalid_monitor", **{**base, "monitor": "wrong"})
        expect(args.socket, "missing_index", monitor=0, lifecycle="keep")
        expect(args.socket, "tag_index_out_of_range", **{**base, "index": 999})
        expect(args.socket, "invalid_tag_id", monitor=0, tagId="not-a-tag", lifecycle="keep")
        expect(args.socket, "unknown_tag", monitor=0, tagId="t-deadbeef", lifecycle="keep")
        expect(args.socket, "invalid_lifecycle", **{**base, "lifecycle": "surprise"})
        expect(args.socket, "invalid_timeout", **{**base, "timeoutMs": 1})
        expect(args.socket, "invalid_timeout", **{**base, "timeoutMs": "slow"})
        expect(args.socket, "invalid_create", **{**base, "create": "yes"})
        expect(args.socket, "invalid_follow", **{**base, "follow": "no"})
        expect(args.socket, "invalid_label", **{**base, "label": "x" * 200})
        expect(args.socket, "lifecycle_conflict", **{**base, "lifecycle": "delete-empty-pristine"})

        missing = call(args.socket, "placement/status")
        assert missing["errorCode"] == "missing_placement_token", missing
        unknown = call(args.socket, "placement/cancel", placementToken="p-unknown")
        assert unknown["errorCode"] == "unknown_placement_token", unknown

        # Deleting a pending destination produces a terminal failed state.
        created = call(args.socket, "tag/create", monitor=0, index=1, select=False)
        assert created["ok"], created
        pending = call(args.socket, "placement/prepare", monitor=0, index=1, lifecycle="keep", timeoutMs=5000)
        assert pending["ok"], pending
        deleted = call(args.socket, "tag/delete", monitor=0, index=1, select=False)
        assert deleted["ok"], deleted
        status = call(args.socket, "placement/status", placementToken=pending["result"]["placementToken"])
        assert status["result"]["state"] == "failed", status

        # Fill dynamic tags to the configured limit and verify the explicit error.
        tags = call(args.socket, "tags/list")["result"]["tags"]
        original = len(tags)
        while len(call(args.socket, "tags/list")["result"]["tags"]) < 31:
            count = len(call(args.socket, "tags/list")["result"]["tags"])
            assert call(args.socket, "tag/create", monitor=0, index=count, select=False)["ok"]
        expect(args.socket, "maximum_tag_count", monitor=0, create=True, index=31, lifecycle="keep")
        while len(call(args.socket, "tags/list")["result"]["tags"]) > original:
            count = len(call(args.socket, "tags/list")["result"]["tags"])
            assert call(args.socket, "tag/delete", monitor=0, index=count - 1, select=False)["ok"]

        print("placement validation/error integration passed")
    finally:
        client.terminate()
        try:
            client.wait(timeout=3)
        except subprocess.TimeoutExpired:
            client.kill()


if __name__ == "__main__":
    main()
