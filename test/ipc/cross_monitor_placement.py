#!/usr/bin/env python3
import argparse
import os
import subprocess
import time

from background_placement import active_window, client_by_title, request, wait_until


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
        foreground = subprocess.Popen([args.client, "--title", "cross-foreground", "--seconds", "30"], env=env)
        processes.append(foreground)
        wait_until(lambda: client_by_title(args.socket, "cross-foreground"))
        monitors_before = request(args.socket, "monitors/list")["monitors"]
        assert len(monitors_before) >= 2
        active_before = active_window(env)

        placement = request(
            args.socket,
            "placement/prepare",
            monitor=1,
            create=True,
            index=1,
            lifecycle="delete-empty-pristine",
            label="cross-monitor",
            timeoutMs=5000,
            follow=False,
        )
        token = placement["placementToken"]
        placed_env = env.copy()
        placed_env["DWM_PLACEMENT_TOKEN"] = token
        background = subprocess.Popen([args.client, "--title", "cross-background", "--seconds", "30"], env=placed_env)
        processes.append(background)
        wait_until(lambda: request(args.socket, "placement/status", placementToken=token)["state"] == "fulfilled")
        client = wait_until(lambda: client_by_title(args.socket, "cross-background"))
        monitors_after = request(args.socket, "monitors/list")["monitors"]

        assert client["monitor"] == 1 and not client["visible"] and client["tags"] == 2
        assert monitors_before[0]["focused"] and monitors_after[0]["focused"]
        assert monitors_before[0]["selectedClient"] == monitors_after[0]["selectedClient"]
        assert monitors_before[0]["selectedTags"] == monitors_after[0]["selectedTags"]
        assert monitors_before[1]["selectedTags"] == monitors_after[1]["selectedTags"]
        assert active_before == active_window(env)
        print("cross-monitor background placement integration passed")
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
