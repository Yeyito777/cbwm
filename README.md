# cbwm

A tiling window manager for X11, written in C!, a language whose programs can be
changed while they run: edit cbwm's code, `cbwm apply`, and the desktop goes on
with the new code, every window where it was.

It is a rewrite of a [dwm](https://dwm.suckless.org) fork and works like it:
workspaces, a master and stack or columns, floating windows, a bar with the
root window's name as status. Added to that are workspaces that are made and
deleted as needed, sessions that come back, and a control socket.

## Install

Needs a C compiler, FreeType, fontconfig, and
[`cbang`](https://github.com/Yeyito777/cbang), the C! compiler, in `PATH`. For
cbwm it can be built with `make NATIVE=0`, without a graphics driver.

```sh
make
sudo make install CBANG="$(realpath "$(command -v cbang)")"
```

In `~/.xinitrc`: `exec cbwm`, or `exec cbwm --persist` to bring back the windows
of the last session.

## Change it

The first start puts the source in `~/.config/cbwm/changeable` (or link that
directory to `wm/` here). Keys, colours and rules are in `config.cbang`, a
function that runs every tick.

| | |
|---|---|
| `cbwm apply` | bring in the source as it is now. If it does not compile, nothing happens; if it fails when it runs, cbwm goes back |
| `cbwm undo` | the version before the last `apply`; again to return |
| `cbwm check` | only compile |
| `cbwm restart` | start again from the installed binary, for a new `starter/` or cbang |
| `cbwm log` | what it wrote |
| `cbwm errors`, `status`, `perf`, `dump NAME` | as `cbang` does |

What runs is a copy in `~/.runtime/cbwm/program`, so an unfinished edit is in
nobody's way.

## How it is made

- `wm/changeable/`: the window manager, in C!. It speaks the X protocol itself
  and never waits: a tick handles what has arrived and sends what follows from
  it. Questions to the server are answered in a later tick.
- `starter/`: what a C! program cannot do by itself, in C: start programs, read
  `/proc`, write files (on another thread), turn fonts into pixels. It also
  starts the C! program, and starts it again if it dies. The new one takes the
  windows over as they are; if a program keeps dying, the last one that worked
  is used.

| file | |
|---|---|
| `config.cbang` | keys, buttons, colours, rules |
| `main.cbang` | the tick, starting, monitors, ending |
| `model.cbang` | windows, monitors, workspaces |
| `windows.cbang` | windows that come, change and go |
| `layout.cbang`, `focus.cbang`, `tags.cbang` | where windows are, which one has the keyboard, workspaces |
| `actions.cbang`, `input.cbang` | what keys and buttons do |
| `bar.cbang` | the bar |
| `session.cbang` | saved windows, handing over to the next process |
| `agents.cbang`, `ipc.cbang`, `json.cbang` | windows that others place, the control socket |
| `wire.cbang`, `events.cbang`, `starter.cbang`, `text.cbang` | X, the starter, text |

More: [the control socket](doc/ipc.md), [workspaces for agents](doc/agents.md).

## Coming from dwm

A dwm with the same restart handover can be replaced while it runs, and back: put the other binary in place and
send `SIGUSR1`. It uses dwm's names where tools rely on them: the socket
`dwm-$DISPLAY.sock`, `DWM_RUNTIME_DIR`, `DWM_IPC_SOCKET`, `_DWM_SAVE_ARGV`,
and `~/.runtime/dwm` becomes a link to `~/.runtime/cbwm`.

## Tests

```sh
make test                                     # needs Xephyr, xrandr, setxkbmap, python-xlib, numpy
python3 test/parity.py /usr/local/bin/dwm     # the same random steps on dwm and cbwm, compared to the pixel
```
