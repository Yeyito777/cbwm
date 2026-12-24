# Workspaces for agents

A program started by an AI agent should not take over the workspace somebody is
working on. If it is started with these variables in its environment, its
windows go to a workspace of their own, at the far right, without focus:

- `DWM_AI_TOKEN`: which windows belong together. The one that counts.
- `DWM_AI_LABEL`: a name for people.
- `DWM_AI_TAG=1`, `DWM_AI_POLICY=autodelete-pristine`: information only.

`dwm-ai-launch --token TOKEN [--label LABEL] -- COMMAND` sets them:

```sh
dwm-ai-launch --token vm:devbox --label "vm: devbox" -- virt-viewer devbox
```

cbwm finds the token by the window's process (`_NET_WM_PID`, else what the X
server knows) and its ancestors, in `/proc/PID/environ`. A C! program that had
waited to be used (`cbang --spare`) names who asked for it in
`_CBANG_STARTED_BY`: then that process and its ancestors count. A dialog belongs with
the window it is for. Xephyr windows with the instance `exo-xenv-NAME` and a
title that begins with `xenv: ` count as an agent's even without the variables.

## The workspace

- The first window with a token makes the workspace; later ones join it.
- While only windows with its token are on it, the workspace has its own colour
  in the bar (`PLUM` and `ORCHID` in config.cbang) and goes away when the last
  of them closes.
- Once any other window is on it, it is a workspace like the rest and stays.
- It is saved and restored like the rest.

A caller that wants a particular place asks for one with `placement/prepare`
([ipc.md](ipc.md)). If a program has both tokens, the placement decides.
