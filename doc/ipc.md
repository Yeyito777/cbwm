# The control socket

cbwm speaks JSON lines over a Unix socket. It keeps the name that dwm's had, so
tools for one work with the other: `$XDG_RUNTIME_DIR/dwm-$DISPLAY.sock`, with
every character of the display but letters, digits, `_`, `-` and `.` as `_`; set `DWM_IPC_SOCKET` to use an explicit
path. The socket is mode `0600` and close-on-exec.

A client opens one connection, sends one JSON object followed by a newline,
reads one JSON object followed by a newline, and closes the connection. Requests
are limited to 16,384 bytes and must arrive within five seconds. A
partial or slow request does not hold up window management.

Successful response:

```json
{"id":1,"ok":true,"result":{}}
```

Error response:

```json
{"id":1,"ok":false,"error":"unknown monitor","errorCode":"unknown_monitor"}
```

`error` remains a human-readable string for compatibility. New clients should
also inspect `errorCode`.

## Discovery and read methods

Start with:

```json
{"id":1,"method":"hello"}
```

The response advertises capabilities. Read-only methods are:

- `monitors/list`
- `tags/list`
- `clients/list`

`tags/list` includes both the current zero-based `index` and a runtime-stable
`id` such as `t-c3efed826bb0f1af`. Indices and bit masks compact when dynamic
tags are inserted or deleted. A tag ID remains attached to the same logical tag
through insertion, deletion below it, tag swaps and restarts of cbwm. A new
session has new ones.

`clients/list` returns all managed clients, including hidden clients, and
includes `placementToken` when a client was placed before first map.

## Workspace/tag methods

Create a tag at an exact zero-based insertion index without changing view or
focus:

```json
{"id":1,"method":"tag/create","monitor":0,"index":2,"select":false}
```

Without `index`, a tag is created beside the highest currently visible tag;
`side` may be `left` or `right`. `select` defaults to `true`, so background
callers must explicitly send `false`.

View a tag:

```json
{"id":1,"method":"tag/view","monitor":0,"index":2,"mode":"replace"}
```

`mode` is `replace`, `add`, `remove`, or `toggle`. This is intentionally a
foreground operation.

Delete an empty background tag without switching:

```json
{"id":1,"method":"tag/delete","monitor":0,"index":2,"select":false}
```

Deletion refuses occupied tags unless `force` is true. Deleting a selected tag
necessarily chooses a surviving view. Forced deletion removes the assignment
and assigns otherwise-untagged clients to a surviving current tag.

## Client methods

Retag a client without following it:

```json
{"id":1,"method":"client/tag","window":"0x60000a","index":2,"mode":"replace","follow":false}
```

`mode` is `replace`, `add`, `remove`, or `toggle`; a client may not be removed
from its last tag. The destination index belongs to the client's current
monitor. This method does not move a client across monitors. `follow=false` is
the default. Moving the currently selected client to a hidden tag must choose a
replacement focused client, but moving an already-background client preserves
focus.

Retagging can demote a contaminated AI/placement-owned destination or delete an
emptied pristine source. Refresh `tags/list` after mutations and use the client
state returned by `client/tag` rather than assuming the requested index remains
current.

`client/show`, `client/focus`, `session/prepare`, and `session/restore` are
foreground/reveal operations. They are intentionally separate from background
placement.

## Background placement protocol

Placement reservations associate an opaque launch token with a stable
monitor/tag destination before a process creates an X window. cbwm does not
spawn the command; the caller prepares a reservation and launches the process
with the returned token in its environment.

### Prepare an existing workspace

By index:

```json
{
  "id":1,
  "method":"placement/prepare",
  "monitor":0,
  "index":2,
  "create":false,
  "lifecycle":"keep",
  "label":"background editor",
  "timeoutMs":10000,
  "follow":false
}
```

By runtime-stable tag ID:

```json
{
  "id":1,
  "method":"placement/prepare",
  "monitor":0,
  "tagId":"t-c3efed826bb0f1af",
  "lifecycle":"keep",
  "timeoutMs":10000
}
```

### Atomically create an exact-position workspace

```json
{
  "id":1,
  "method":"placement/prepare",
  "monitor":1,
  "create":true,
  "index":3,
  "lifecycle":"delete-empty-pristine",
  "label":"temporary browser",
  "timeoutMs":10000,
  "follow":false
}
```

Creation does not change the selected monitor, any view, or the input focus. Existing tagsets and client masks shift
together, preserving the logical visible workspace.

The result contains:

```json
{
  "placementToken":"p-1861b5efe4ba82dfcb834466fc933f5b",
  "state":"pending",
  "lifecycle":"delete-empty-pristine",
  "monitor":1,
  "tagId":"t-e1de8c7f08105d9c",
  "ownsTag":true,
  "follow":false,
  "matched":0,
  "expiresInMs":10000,
  "tag":{},
  "windows":[]
}
```

The caller then launches the command with:

```sh
DWM_PLACEMENT_TOKEN=p-1861b5efe4ba82dfcb834466fc933f5b command args...
```

When cbwm manages a window, it walks the `_NET_WM_PID` process ancestry and reads
complete `/proc/<pid>/environ` files. A valid placement token is resolved before
attach, arrange, or map. cbwm assigns the destination monitor/tag, arranges a
hidden tiled workspace temporarily, and sets an initial-map-only no-focus flag.
The client remains normally focusable later.

The first matched window changes the reservation to `fulfilled`. Additional
non-transient top-level windows carrying the same token are grouped onto the
same destination while the reservation remains allocated. Transient/dialog
children inherit their placed leader's monitor, tags, and no-focus behavior.
Only the first matched window may follow when `follow=true`; later group windows
do not steal focus.

### Status

```json
{"id":1,"method":"placement/status","placementToken":"p-..."}
```

States are:

- `pending`
- `fulfilled`
- `canceled`
- `expired`
- `failed`

Status includes the tag's current post-compaction index and all currently
managed window IDs carrying the placement token.

### Cancel

```json
{"id":1,"method":"placement/cancel","placementToken":"p-..."}
```

Cancellation is idempotent while the reservation remains retained. It stops
future routing. If the reservation created an empty, hidden workspace, that
workspace is deleted. A selected workspace is retained rather than changing the
user's view. Existing placed clients are not closed.

### Timeouts and capacity

Pending reservations expire after `timeoutMs`, from 100 to 600,000 ms. Expiry
cleans an owned empty hidden workspace without changing focus. Reservations are
bounded; terminal reservations are retained briefly for status and recycled
when capacity is needed. Tokens are generated from system randomness and are
not caller-selected authority.

## Lifecycle semantics

### `keep`

The destination is an ordinary dynamic workspace. It remains after placed
windows close. Existing occupied workspaces may be used.

### `delete-empty-pristine`

The destination must initially be empty and unowned, or be created atomically by
the reservation. While pending it is protected from empty-tag deletion. Once a
placed window arrives, the tag remains placement-owned while every occupant has
the same placement token. When it becomes empty, it is deleted and higher tag
indices compact.

If an unrelated or differently placed client enters, the tag is demoted to a
normal `keep` workspace. It will no longer auto-delete. This prevents a
background helper from deleting user-owned content.

`DWM_AI_POLICY` belongs to [workspaces for agents](agents.md). Generic
placement lifecycle is determined only by the reservation and is not silently
converted into AI ownership.

## Focus guarantees

With `follow=false`, preparing and fulfilling a placement does not change:

- the selected monitor
- any monitor's visible tag mask
- the currently selected client
- `_NET_ACTIVE_WINDOW`
- X input focus

The bar and hidden workspace geometry may be redrawn. `follow=true` explicitly
opts into switching to and focusing the first placed client.

A desktop nested in another (in Xephyr) has a socket of its own; nothing asked
of it changes the desktop around it.

## Error codes

Placement-specific errors include:

- `unknown_monitor`
- `missing_index`
- `tag_index_out_of_range`
- `invalid_tag_id`
- `unknown_tag`
- `maximum_tag_count`
- `invalid_lifecycle`
- `lifecycle_conflict`
- `invalid_timeout`
- `window_lock_active`
- `placement_capacity`
- `missing_placement_token`
- `unknown_placement_token`

Transport errors include `invalid_json`, `request_too_large`, `request_timeout`
and `connection_capacity`. A connection that ends before the newline gets no
answer.

## Troubleshooting and limitations

- A client must publish `_NET_WM_PID` for process-environment placement.
  `_CBANG_STARTED_BY` goes before it, for a program that ran before it was asked for.
- Applications that delegate window creation to an already-running
  single-instance process may not inherit `DWM_PLACEMENT_TOKEN`; their window
  can miss the reservation. A future window-property or startup-notification-ID
  fallback may cover this case.
- A missing, expired, or invalid placement token fails closed for focus: cbwm
  does not focus the new client, although it cannot route it to a missing
  destination.
- Use `tagId` or the current tag object returned by status when other tools may
  insert/delete dynamic tags concurrently.
- Placement can choose a different monitor before map. Post-map `client/tag`
  still cannot move across monitors.
- Window lock rejects placement preparation so automation cannot bypass the
  user's lock state.
