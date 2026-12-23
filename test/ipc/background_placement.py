#!/usr/bin/env python3
import argparse
import json
import os
import socket
import subprocess
import time


def request(path, method, **params):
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
    response = json.loads(data.split(b"\n", 1)[0])
    if not response.get("ok"):
        raise AssertionError(response)
    return response["result"]


def wait_until(predicate, timeout=5):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = predicate()
        if value:
            return value
        time.sleep(0.05)
    raise AssertionError("condition timed out")


def active_window(env):
    return subprocess.check_output(["xdotool", "getactivewindow"], env=env, text=True).strip()


def client_by_title(path, title):
    for client in request(path, "clients/list")["clients"]:
        if client["title"] == title:
            return client
    return None


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--socket", required=True)
    parser.add_argument("--display", required=True)
    parser.add_argument("--client", required=True)
    args = parser.parse_args()
    env = os.environ.copy()
    env["DISPLAY"] = args.display
    processes = []

    try:
        foreground = subprocess.Popen([args.client, "--title", "placement-foreground", "--seconds", "60"], env=env)
        processes.append(foreground)
        wait_until(lambda: client_by_title(args.socket, "placement-foreground"))
        before_monitor = request(args.socket, "monitors/list")["monitors"][0]
        before_active = active_window(env)

        placement = request(
            args.socket,
            "placement/prepare",
            monitor=0,
            create=True,
            index=1,
            lifecycle="delete-empty-pristine",
            label="integration background",
            timeoutMs=5000,
            follow=False,
        )
        token = placement["placementToken"]
        target_id = placement["tagId"]
        placed_env = env.copy()
        placed_env["DWM_PLACEMENT_TOKEN"] = token
        placed_env["DWM_TEST_LARGE_ENVIRONMENT"] = "x" * 20000
        background = subprocess.Popen(
            [args.client, "--title", "placement-background", "--second", "--transient", "--fullscreen", "--seconds", "60"],
            env=placed_env,
        )
        processes.append(background)
        wait_until(lambda: request(args.socket, "placement/status", placementToken=token)["state"] == "fulfilled")
        wait_until(lambda: len(request(args.socket, "placement/status", placementToken=token)["windows"]) == 3)

        after_monitor = request(args.socket, "monitors/list")["monitors"][0]
        assert before_monitor["selectedTags"] == after_monitor["selectedTags"], (before_monitor, after_monitor)
        assert before_monitor["selectedClient"] == after_monitor["selectedClient"], (before_monitor, after_monitor)
        assert before_active == active_window(env), (before_active, active_window(env))
        clients = [c for c in request(args.socket, "clients/list")["clients"] if c.get("placementToken") == token]
        assert len(clients) == 3 and all(not c["visible"] and c["monitor"] == 0 for c in clients)
        assert any(c["fullscreen"] for c in clients)
        assert any(c["floating"] for c in clients)

        # Stable identity survives insertion and deletion below the destination.
        request(args.socket, "tag/create", monitor=0, index=0, select=False)
        shifted = request(args.socket, "placement/status", placementToken=token)
        assert shifted["tagId"] == target_id and shifted["tag"]["index"] == 2
        request(args.socket, "tag/delete", monitor=0, index=0, select=False)
        shifted = request(args.socket, "placement/status", placementToken=token)
        assert shifted["tagId"] == target_id and shifted["tag"]["index"] == 1
        assert before_active == active_window(env)

        background.terminate()
        background.wait(timeout=5)
        processes.remove(background)
        wait_until(lambda: all(t["id"] != target_id for t in request(args.socket, "tags/list")["tags"]), timeout=5)
        assert before_active == active_window(env)

        # A differently placed client contaminates and safely demotes an owned tag.
        owner = request(args.socket, "placement/prepare", monitor=0, create=True, index=1,
                        lifecycle="delete-empty-pristine", timeoutMs=5000, follow=False,
                        label="contamination owner")
        owner_env = env.copy()
        owner_env["DWM_PLACEMENT_TOKEN"] = owner["placementToken"]
        owner_process = subprocess.Popen([args.client, "--title", "placement-owner", "--seconds", "60"], env=owner_env)
        processes.append(owner_process)
        wait_until(lambda: request(args.socket, "placement/status", placementToken=owner["placementToken"])["state"] == "fulfilled")
        foreign = request(args.socket, "placement/prepare", monitor=0, index=0, create=False,
                          lifecycle="keep", timeoutMs=5000, follow=False, label="contaminant")
        foreign_env = env.copy()
        foreign_env["DWM_PLACEMENT_TOKEN"] = foreign["placementToken"]
        foreign_process = subprocess.Popen([args.client, "--title", "placement-contaminant", "--seconds", "60"], env=foreign_env)
        processes.append(foreign_process)
        foreign_client = wait_until(lambda: client_by_title(args.socket, "placement-contaminant"))
        request(args.socket, "client/tag", window=foreign_client["win"], index=1, mode="replace", follow=False)
        demoted = request(args.socket, "placement/status", placementToken=owner["placementToken"])
        assert demoted["lifecycle"] == "keep" and not demoted["tag"]["placementManaged"]
        owner_process.terminate(); foreign_process.terminate()
        owner_process.wait(timeout=5); foreign_process.wait(timeout=5)
        processes.remove(owner_process); processes.remove(foreign_process)
        wait_until(lambda: request(args.socket, "placement/status", placementToken=owner["placementToken"])["tag"]["occupied"] == 0)
        request(args.socket, "tag/delete", monitor=0, index=1, select=False)

        # Expiry and explicit cancellation clean owned empty workspaces.
        count = len(request(args.socket, "tags/list")["tags"])
        expiring = request(args.socket, "placement/prepare", monitor=0, create=True, index=count,
                           lifecycle="delete-empty-pristine", timeoutMs=200, follow=False)
        time.sleep(0.4)
        assert request(args.socket, "placement/status", placementToken=expiring["placementToken"])["state"] == "expired"
        assert len(request(args.socket, "tags/list")["tags"]) == count
        canceling = request(args.socket, "placement/prepare", monitor=0, create=True, index=count,
                            lifecycle="keep", timeoutMs=5000, follow=False)
        canceled = request(args.socket, "placement/cancel", placementToken=canceling["placementToken"])
        assert canceled["canceled"] and canceled["workspaceDeleted"]
        assert request(args.socket, "placement/cancel", placementToken=canceling["placementToken"])["canceled"]
        assert before_active == active_window(env)

        # Follow is an explicit foreground opt-in and applies to the first match.
        following = request(args.socket, "placement/prepare", monitor=0, create=True, index=1,
                            lifecycle="keep", timeoutMs=5000, follow=True, label="follow integration")
        follow_env = env.copy()
        follow_env["DWM_PLACEMENT_TOKEN"] = following["placementToken"]
        followed = subprocess.Popen([args.client, "--title", "placement-followed", "--seconds", "60"], env=follow_env)
        processes.append(followed)
        wait_until(lambda: request(args.socket, "placement/status", placementToken=following["placementToken"])["state"] == "fulfilled")
        followed_client = wait_until(lambda: client_by_title(args.socket, "placement-followed"))
        followed_monitor = request(args.socket, "monitors/list")["monitors"][0]
        assert followed_monitor["selectedTags"] == followed_client["tags"]
        assert followed_monitor["selectedClient"] == followed_client["win"]
        assert int(active_window(env)) == int(followed_client["win"], 16)
        request(args.socket, "tag/view", monitor=0, index=0, mode="replace")
        followed.terminate()
        followed.wait(timeout=5)
        processes.remove(followed)
        follow_status = request(args.socket, "placement/status", placementToken=following["placementToken"])
        if follow_status["tag"] and follow_status["tag"]["occupied"] == 0:
            request(args.socket, "tag/delete", monitor=0, index=follow_status["tag"]["index"], select=False)

        print("background placement integration passed")
    finally:
        for process in reversed(processes):
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    process.kill()


if __name__ == "__main__":
    main()
