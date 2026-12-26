#!/usr/bin/env python3
"""cbwm's own tests, each on a desktop of its own. test_wm.py [NAME... | -NAME...] [-j N]"""
import copy, shlex, sys, traceback
from concurrent.futures import ThreadPoolExecutor
from desk import *

TESTS = {}
def test(screens=('960x600',), args=(), **k):
    def add(f): TESTS[f.__name__] = (f, dict(screens=screens, args=args, **k)); return f
    return add
def same(a, b, what=''):
    d = difference(a, b)
    if d: raise AssertionError(what + '\n   ' + '\n   '.join(l[:300] for l in d[:12]))
def eq(a, b, what=''):
    if a != b: raise AssertionError(f'{what}: {a!r} is not {b!r}')
def tags(d): return d.rq('tags/list')['tags']
def client(d, name): return next(c for c in d.rq('clients/list')['clients'] if int(c['win'], 16) == d.windows[name].id)
def program(d): return int(subprocess.run(['pgrep', '-P', str(d.wm.pid), '-x', 'cbang'], capture_output=True, text=True).stdout.split()[0])
def settle(d, s=.4): time.sleep(s)
def furnish(d):
    """Some windows on some workspaces, one floating, one fullscreen, one an agent's."""
    d.key('alt+o'); d.key('alt+o'); d.key('alt+1'); time.sleep(.2)
    for n in ('a', 'b', 'c'): d.win(n)
    d.key('alt+2'); d.win('e'); d.win('f', 'dialog', 'size=300x200', 'at=100,100')
    d.key('alt+3'); d.win('g', 'fullscreen'); d.key('alt+1'); time.sleep(.2); d.agent('x', 't1')
    d.key('alt+l'); d.key('alt+j'); settle(d)
def snapshot(d):
    return d.state(), [t['id'] for t in tags(d)], [c['title'] for c in d.rq('clients/list')['clients']]

# --- keeping the desktop through changes of the program ------------------------------

@test()
def crash(d):
    """The program is killed: a new one takes the windows over as they are."""
    furnish(d); a, shot = snapshot(d), d.shot()
    for how in (signal.SIGKILL, signal.SIGSEGV):
        old = program(d); os.kill(old, how); t = time.time()
        d.until(lambda: subprocess.run(['pgrep', '-P', str(d.wm.pid), '-x', 'cbang'], capture_output=True, text=True).stdout.strip() not in ('', str(old)) and d.listening(), 10, 'it is back')
        back = time.time() - t; settle(d)
        same(a, snapshot(d), 'after a crash'); eq(int((d.shot() != shot).sum()), 0, 'pixels that changed')
    d.key('alt+2'); settle(d); eq(d.state()['monitors'][0]['selectedTags'], 2, 'keys work')
    return f'back in {back * 1e3:.0f} ms'

@test()
def restart(d):
    """SIGUSR1: a new starter, the same process, the same desktop."""
    furnish(d); a, shot, pid = snapshot(d), d.shot(), d.wm.pid
    for i in range(3):
        old = program(d); d.wm.send_signal(signal.SIGUSR1); t = time.time()
        d.until(lambda: not os.path.exists(f'/proc/{old}') and d.listening(), 10, 'it is back')
        back = time.time() - t; settle(d)
        same(a, snapshot(d), 'after a restart'); eq(int((d.shot() != shot).sum()), 0, 'pixels that changed')
    eq(d.wm.poll(), None, 'the starter lives'); return f'back in {back * 1e3:.0f} ms'

def restart_until_read(d, w):
    """Return when the successor reads this window's handover property."""
    w.change_attributes(event_mask=X.PropertyChangeMask)
    handover = d.atom('_DWM_RESTART')
    d.d.sync()
    old = program(d)
    eq(int((d.runtime / 'pid').read_text()), d.wm.pid)
    subprocess.run([CBWM, 'restart'], env=d.env, check=True, timeout=5)
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        if not d.d.pending_events():
            select.select([d.d], [], [], max(0, deadline - time.monotonic()))
            continue
        e = d.d.next_event()
        if e.type == X.PropertyNotify and e.window.id == w.id and e.atom == handover and e.state == X.PropertyDelete:
            return old
    raise AssertionError('handover property was not read')

@test(args=['--persist'])
def restart_map(d):
    """A new map request may reach the successor before its startup window list."""
    owner = d.win('owner')
    w = d.root.create_window(100, 100, 300, 200, 0, X.CopyFromParent, X.InputOutput, X.CopyFromParent)
    w.set_wm_name('opening')
    w.set_wm_class('opening', 'Win')
    try:
        old = restart_until_read(d, d.root)
        w.map()
        d.d.flush()
        d.until(lambda: not os.path.exists(f'/proc/{old}') and d.listening(), 10, 'restarted')
        d.until(lambda: set(d.managed()) == {owner.id, w.id} and d.geometry(w.id)[5],
                2, 'new window managed and mapped')
        eq(sorted(d.prop(d.root, '_NET_CLIENT_LIST')), sorted([owner.id, w.id]))
    finally:
        w.destroy()
        d.d.sync()

@test(args=['--persist'])
def restart_withdraw(d):
    """A dialog dismissed while the new manager scans it must stay withdrawn."""
    owner = d.win('owner')
    prompt = d.win('prompt', f'transient={owner.id}')
    w = d.d.create_resource_object('window', prompt.id)
    # The successor reads the dialog's property after querying map state.
    old = restart_until_read(d, w)
    prompt.say('withdraw')
    new = d.win('new', managed=False)
    d.until(lambda: not os.path.exists(f'/proc/{old}') and d.listening(), 10, 'restarted')
    d.until(lambda: set(d.managed()) == {owner.id, new.id} and not d.geometry(prompt.id)[5],
            2, 'dialog withdrawn and new window managed')
    prompt.say('map')
    d.until(lambda: prompt.id in d.managed() and d.geometry(prompt.id)[5], 2, 'dialog explicitly reopened')

@test()
def restart_attention(d):
    """Taking over the desktop should not briefly focus an urgent background client."""
    owner = d.win('owner')
    dialog = d.win('dialog', f'transient={owner.id}')
    d.until(lambda: d.focused() == 'dialog', 2, 'dialog focused')
    owner.say('activate')
    d.until(lambda: d.prop(owner.id, 'WM_HINTS')[0] & 256, 2, 'owner urgent')
    w = d.d.create_resource_object('window', owner.id)
    w.change_attributes(event_mask=X.FocusChangeMask)
    d.d.sync()
    old = program(d)
    d.wm.send_signal(signal.SIGUSR1)
    d.until(lambda: not os.path.exists(f'/proc/{old}') and d.listening(), 10, 'restarted')
    eq(d.focused(), 'dialog')
    eq(d.prop(d.root, '_NET_ACTIVE_WINDOW')[0], dialog.id)
    events = [d.d.next_event() for _ in range(d.d.pending_events())]
    eq(([e.window.id for e in events if e.type == X.FocusIn], d.prop(owner.id, 'WM_HINTS')[0] & 256),
       ([], 256), 'temporary focus and urgency')
    d.drop('dialog')
    d.until(lambda: d.focused() == 'owner', 2, 'owner focused')
    eq(d.prop(owner.id, 'WM_HINTS')[0] & 256, 0)

@test()
def restart_take_focus(d):
    """A client waiting for WM_TAKE_FOCUS must not become active just on restart."""
    owner = d.win('owner')
    dialog = d.win('dialog', f'transient={owner.id}', 'noinput', 'takefocus', 'at=50,50')
    eq(d.prop(d.root, '_NET_ACTIVE_WINDOW')[0], owner.id)
    eq(client(d, 'owner')['focused'], True)
    old = program(d)
    d.wm.send_signal(signal.SIGUSR1)
    d.until(lambda: not os.path.exists(f'/proc/{old}') and d.listening(), 10, 'restarted')
    eq(d.prop(d.root, '_NET_ACTIVE_WINDOW')[0], owner.id)
    eq(client(d, 'owner')['focused'], True)
    eq(d.focused(), 'owner')
    d.rq('client/focus', window=hex(dialog.id))
    eq(client(d, 'dialog')['focused'], True)
    d.until(lambda: d.prop(d.root, '_NET_ACTIVE_WINDOW')[0] == dialog.id, 2, 'dialog active')

@test(wm='COPY:/usr/local/bin/dwm')
def from_dwm(d):
    """dwm restarts into cbwm in place, and back."""
    furnish(d); a, ids, _ = snapshot(d); shot = d.shot(); exe = d.dir / 'dwm'
    for binary, name in ((CBWM, 'cbwm'), ('/usr/local/bin/dwm', 'dwm'), (CBWM, 'cbwm')):
        shutil.copy(binary, d.dir / 'new'); os.rename(d.dir / 'new', exe); d.wm.send_signal(signal.SIGUSR1); t = time.time()
        d.until(lambda: d.listening(name), 15, f'{name} answers')
        took = time.time() - t; settle(d, .6); b = snapshot(d)[0]
        now = copy.deepcopy(b)
        for s in (a, b): [c.pop('geometry', 0) for c in s['clients'] if not c['visible']]     # dwm forgets where hidden ones were
        if name == 'dwm': [s['listed'].sort() for s in (a, b)]                                # and lists windows in another order
        same(a, b, f'after the change to {name}'); a = now
        ys, xs = np.nonzero(d.shot()[15:] != shot[15:]); eq(len(ys), 0, 'pixels below the bar')
    eq(d.wm.poll(), None, 'one process all along'); return f'cbwm took over in {took * 1e3:.0f} ms'

@test(args=['--persist'])
def session(d):
    """Windows that asked for it come back where they were."""
    d.key('alt+o'); d.key('alt+1')
    here = str(HERE / 'win')
    for n, where in (('a', 1), ('b', 1), ('c', 2)):
        d.key(f'alt+{where}'); time.sleep(.1); d.win(n).say(f'save {here} stay name={n} title={n}')
    d.key('alt+2'); d.win('f', 'dialog', 'size=300x200', 'at=100,100').say(f'save {here} stay name=f title=f dialog size=300x200 at=5,5'); d.win('gone')
    settle(d, .6); want = {c['title']: (c['tags'], c['floating'], tuple(c['geometry'].values())) for c in d.rq('clients/list')['clients'] if c['title'] != 'gone'}
    order = [c['title'] for c in d.rq('clients/list')['clients'] if c['title'] != 'gone']
    eq(d.quit(), 0, 'exit code'); eq([n for n, w in d.windows.items() if not w.gone()], [], 'windows left'); files = d.saved()
    eq(sum('.save' in k for k in files), 4, 'saved windows')
    d.start(); d.until(lambda: len(d.rq('clients/list')['clients']) == 4, 10, 'four windows are back'); settle(d, .5)
    have = {c['title']: (c['tags'], c['floating'], tuple(c['geometry'].values())) for c in d.rq('clients/list')['clients']}
    d.key('alt+1'); settle(d); d.key('alt+2'); settle(d)
    have = {c['title']: (c['tags'], c['floating'], tuple(c['geometry'].values())) for c in d.rq('clients/list')['clients']}
    want['c'] = have['c'][:2] + want['c'][2:] if 'gone' in d.windows else want['c']
    eq({k: v[:2] for k, v in have.items()}, {k: v[:2] for k, v in want.items()}, 'workspaces'); eq(have['f'], want['f'], 'the floating window')
    eq([c['title'] for c in d.rq('clients/list')['clients']], order, 'the order')

def undock_during_restart(d):
    # The starter re-execs this private copy between releasing and acquiring X.
    wrapper = d.dir / 'undock'
    wrapper.write_text(f'#!/bin/sh -e\nxrandr --delmonitor B\nexec {shlex.quote(CBWM)} "$@"\n')
    wrapper.chmod(0o700)
    wrapper.replace(d.wm_path)
    d.wm_path = CBWM
    old = program(d)
    d.wm.send_signal(signal.SIGUSR1)
    d.until(lambda: not os.path.exists(f'/proc/{old}') and d.listening(), 10, 'restarted')
    eq(len(d.rq('monitors/list')['monitors']), 1)

@test(wm='COPY:' + CBWM, screens=('1500x500',), xinerama=False, args=['--persist'])
def restart_undocked(d):
    """Closing a window after undocking mid-restart retires its old save as well."""
    split_screen(d)
    d.win('kept').say(f'save {HERE / "win"} stay name=kept')
    d.rq('tag/create', monitor=1)
    gone = d.win('gone', 'fullscreen')
    gone.say(f'save {HERE / "win"} stay name=gone')
    folder = d.runtime / '800x0+700+450/2'
    d.until(lambda: list(folder.glob('*.save')), what='saved on second screen')
    # A different window's record on the same missing screen must survive.
    other = folder / f'win@{gone.id + 1}-{gone.p.pid}.save'
    other.write_text(f"{HERE / 'win'} stay name=other\ntags=2\n")
    undock_during_restart(d)
    eq(client(d, 'gone')['monitor'], 0)
    d.until(lambda: len(list(d.runtime.glob('0x0+800+500/*/*.save'))) == 2,
            what='both saved on remaining screen')
    d.drop('gone')
    eq(d.quit(), 0)
    records = list(d.runtime.glob('*/*/*.save'))
    assert other in records
    d.start()
    d.until(lambda: len(d.managed()) >= len(records), what='saved windows restored')
    eq(sorted(c['title'] for c in d.rq('clients/list')['clients']), ['kept', 'other'])
    eq(len(records), 2)

@test(wm='COPY:' + CBWM, screens=('1500x500',), xinerama=False, args=['--persist'])
def restart_covered_tile(d):
    """On restart, a missing monitor can collapse two workspaces into one."""
    split_screen(d)
    d.rq('tag/view', monitor=1, index=0)
    movie = d.win('movie', 'fullscreen')
    d.rq('tag/create', monitor=1)
    d.win('tiled')
    d.until(lambda: d.focused() == 'tiled', what='tile on second workspace')
    undock_during_restart(d)
    wait_geometry(d, movie, (0, 0, 800, 500, 0, True))
    eq(client(d, 'tiled')['tags'], 1)
    eq(d.state()['stacking'][-1], 'movie')
    d.until(lambda: d.focused() == 'movie', 2, 'visible movie focused after restart')
    eq(d.prop(d.root, '_NET_ACTIVE_WINDOW')[0], movie.id)

def resume_with_movie(d, name, *opts):
    split_screen(d)
    first = d.win(name, *opts)
    d.move(1100, 200)  # keep the pointer off the remaining screen during restore
    d.rq('tag/view', monitor=1, index=0)
    movie = d.win('movie', 'fullscreen')
    # Give the movie a lower saved focus position than the window on monitor 0.
    d.rq('tag/create', monitor=1)
    d.win('unsaved')
    # Restore the movie last so a late fullscreen raise is exercised reliably.
    ready = d.dir / 'ready'
    first.say(f'save {HERE / "win"} stay name={name}')
    movie.say(f"save timeout 8 sh -c 'until test -f {ready}; do sleep .02; done' && exec {HERE / 'win'} stay name=movie")
    d.until(lambda: len(list(d.runtime.glob('*/*/*.save'))) == 2, what='both saved')
    eq(d.quit(), 0)
    subprocess.run(['xrandr', '--delmonitor', 'B'], env=d.env, capture_output=True, check=True)
    d.start()
    d.until(lambda: len(d.managed()) == 1, what='first window restored')
    ready.touch()
    d.until(lambda: len(d.managed()) == 2, what='both restored')
    ids = {c['title']: int(c['win'], 16) for c in d.rq('clients/list')['clients']}
    d.until(lambda: d.geometry(ids['movie']) == (0, 0, 800, 500, 0, True), what='movie fills screen')
    return ids

@test(screens=('1500x500',), xinerama=False, args=['--persist'])
def session_covered_tile(d):
    """Focus positions from different screens cannot put a tile above fullscreen."""
    ids = resume_with_movie(d, 'tiled')
    d.until(lambda: d.d.get_input_focus().focus.id == ids['movie'], 2, 'visible movie focused after resume')
    eq(d.prop(d.root, '_NET_ACTIVE_WINDOW')[0], ids['movie'])

@test(screens=('1500x500',), xinerama=False, args=['--persist'])
def session_covered_dialog(d):
    """A floating dialog that keeps focus must stay above a restored movie."""
    ids = resume_with_movie(d, 'prompt', 'dialog', 'at=100,100', 'size=300x200')
    def on_top():
        stack = [w.id for w in d.root.query_tree().children if w.id in ids.values()]
        return stack == [ids['movie'], ids['prompt']]
    d.until(on_top, 2, 'prompt visible above movie')
    eq(d.d.get_input_focus().focus.id, ids['prompt'])
    eq(d.prop(d.root, '_NET_ACTIVE_WINDOW')[0], ids['prompt'])

@test(screens=('1500x500',), xinerama=False, args=['--persist'])
def session_covered_order(d):
    """Closing a restored movie returns focus to the last tile used under it."""
    split_screen(d)
    d.win('movie', 'fullscreen')
    d.rq('tag/create', monitor=0)
    for name in ('older', 'recent'):
        w = d.win(name)
        d.rq('client/tag', window=hex(w.id), index=0, mode='add')
    d.until(lambda: d.focused() == 'recent', what='recent tile focused on second workspace')
    # Both tiles also belong to the movie's workspace, the first one on resume.
    order = ('recent', 'movie', 'older')
    for name in order:
        gate = d.dir / name
        d.windows[name].say(f"save timeout 8 sh -c 'until test -f {gate}; do sleep .02; done' && exec {HERE / 'win'} stay name={name}")
    d.until(lambda: len(list(d.runtime.glob('*/*/*.save'))) == 3, what='three saved windows')
    eq(d.quit(), 0)
    d.move(1100, 200)  # No pointer crossing when the movie appears.
    d.start()
    d.rq('tag/view', monitor=0, index=0)
    for i, name in enumerate(order, 1):
        (d.dir / name).touch()
        d.until(lambda: len(d.managed()) == i, what=f'{name} returned')
    ids = {c['title']: int(c['win'], 16) for c in d.rq('clients/list')['clients']}
    d.until(lambda: d.d.get_input_focus().focus.id == ids['movie'], what='movie focused')
    d.key('alt+shift+c')
    d.until(lambda: ids['movie'] not in d.managed(), what='movie closed')
    d.until(lambda: d.d.get_input_focus().focus.id == ids['recent'], 2, 'last tile focused')
    eq(d.prop(d.root, '_NET_ACTIVE_WINDOW')[0], ids['recent'])

@test(screens=('1500x500',), xinerama=False, args=['--persist'])
def session_undocked(d):
    """Windows saved on a missing screen still need their workspaces on the survivor."""
    split_screen(d)
    d.rq('tag/view', monitor=1, index=0)
    for _ in range(3):
        d.rq('tag/create', monitor=1, select=False)
    both = d.win('both')
    d.rq('client/tag', window=hex(both.id), index=2, mode='add')
    d.rq('tag/view', monitor=1, index=1)
    d.win('second')
    for name in ('both', 'second'):
        d.windows[name].say(f'save {HERE / "win"} stay name={name} title={name}')
    d.until(lambda: len(list(d.runtime.glob('800x0+700+450/*/*.save'))) == 2, what='both saved')
    eq(d.quit(), 0)
    subprocess.run(['xrandr', '--delmonitor', 'B'], env=d.env, capture_output=True, check=True)
    d.start()
    d.until(lambda: len(d.managed()) == 2, what='both windows returned')
    eq({c['title']: c['tags'] for c in d.rq('clients/list')['clients']}, {'both': 5, 'second': 2})
    eq(len(tags(d)), 3, 'only workspaces needed by the saved windows')

def save_siblings(d):
    app = d.win('one', 'sibling=two')
    d.until(lambda: len(d.managed()) == 2, what='both windows managed')
    for c in d.rq('clients/list')['clients']:
        eq(c['pid'], app.p.pid)
        w = d.d.create_resource_object('window', int(c['win'], 16))
        command = f"{HERE / 'win'} stay name={c['title']}"
        w.change_property(d.atom('_DWM_SAVE_ARGV'), Xatom.STRING, 8, command.encode())
        w.set_wm_name('saved')
    d.d.sync()
    d.until(lambda: all(c['title'] == 'saved' for c in d.rq('clients/list')['clients']),
            what='save requests processed')
    return app

@test(args=['--persist'])
def session_upgrade(d):
    """A live update must rewrite both siblings even if their save hashes are current."""
    app = save_siblings(d)
    def files():
        return list(d.runtime.glob('*/*/*.save'))
    d.until(lambda: len(files()) == 2, what='both commands saved')
    # Recreate the single shared file and the missing migration fields of
    # an older build. The two cached hashes survive the code change.
    a, b = files()
    a.rename(a.with_name(f'win-{app.p.pid}.save'))
    b.unlink()
    p = d.runtime / 'program'
    for name in ('model', 'session', 'main'):
        f = p / 'changeable' / f'{name}.cbang'
        text = f.read_text().replace('save_by_window', 'new_save_by_window')
        f.write_text(text.replace('save_names_checked', 'new_save_names_checked'))
    old = program(d)
    subprocess.run(['cbang', 'apply', str(p)], env=d.env, check=True)
    eq(program(d), old)
    d.until(lambda: len(files()) == 2, 2, 'both files rewritten without client changes')
    eq(sorted(f.read_text().splitlines()[0].split('name=')[-1] for f in files()), ['one', 'two'])

@test(args=['--persist'])
def session_siblings(d):
    """Two windows from one process can request separate restores on the same tag."""
    save_siblings(d)
    eq(d.quit(), 0)
    eq(len(list(d.runtime.glob('*/*/*.save'))), 2, 'one file per window')
    d.start()
    d.until(lambda: len(d.managed()) == 2, what='both windows restored')
    eq(sorted(c['title'] for c in d.rq('clients/list')['clients']), ['one', 'two'])

@test(args=['--persist'])
def session_sibling_clear(d):
    """Clearing one sibling's save leaves the other's command intact."""
    app = save_siblings(d)
    def files():
        return list(d.runtime.glob('*/*/*.save'))
    d.until(lambda: len(files()) == 2, what='both saved')
    w = d.d.create_resource_object('window', app.id)
    w.delete_property(d.atom('_DWM_SAVE_ARGV'))
    d.d.sync()
    d.until(lambda: len(files()) == 1, what='one remaining save')
    eq(d.quit(), 0)
    d.start()
    d.until(lambda: len(d.managed()) == 1, what='remaining sibling restored')
    eq(d.rq('clients/list')['clients'][0]['title'], 'two')

@test(args=['--persist'])
def session_existing_siblings(d):
    """Match surviving windows by identity, even when the file and X orders differ."""
    eq(d.quit(), 0)
    app = d.win('one', 'sibling=two', managed=False)
    d.until(lambda: len(d.root.query_tree().children) == 2, what='two surviving windows')
    folder = d.runtime / '0x0+960+600/1'
    folder.mkdir(parents=True, exist_ok=True)
    expected = {}
    windows = {}
    for i, w in enumerate(d.root.query_tree().children):
        x = 60 + 420 * i
        expected[w.id] = (x, 85, 300, 200)
        path = folder / f'win@{w.id}-{app.p.pid}.save'
        windows[path] = w
        path.write_text(f"{HERE / 'win'} stay name=untitled\nisfloating=1\nx={x}\ny=85\nw=300\nh=200\n")
    windows[next(folder.glob('*.save'))].configure(stack_mode=X.Above)
    d.d.sync()
    d.start()
    d.until(lambda: len(d.managed()) == 2, what='both managed')
    eq(set(d.managed()), set(expected))
    d.until(lambda: {wid: d.geometry(wid)[:4] for wid in expected} == expected,
            what='each surviving window in its own place')

@test(args=['--persist'])
def session_legacy(d):
    """Take over an old program-pid file without leaving a second launch record."""
    app = d.win('app')
    app.say(f'save {HERE / "win"} stay name=app')
    def files():
        return list(d.runtime.glob('*/*/*.save'))
    path = d.until(files, what='app saved')[0]
    legacy = path.with_name(f'win-{app.p.pid}.save')
    path.rename(legacy)
    old = program(d)
    d.wm.send_signal(signal.SIGUSR1)
    d.until(lambda: not os.path.exists(f'/proc/{old}') and d.listening(), 10, 'restarted')
    d.until(lambda: files() == [path], what='one migrated file')
    eq(d.quit(), 0)
    path.rename(legacy)
    d.start()
    d.until(lambda: len(d.managed()) == 1, what='legacy session restored')
    eq(d.rq('clients/list')['clients'][0]['title'], 'app')

def tile_dialog(d, *opts):
    dialog = d.win('dialog', *opts, 'size=300x200', 'at=100,100')
    wait_geometry(d, dialog, (100, 100, 300, 200, 1, True))
    d.click(150, 150, 2, 'alt')
    d.until(lambda: not client(d, 'dialog')['floating'], what='dialog tiled')
    d.until(lambda: d.geometry(dialog.id)[2] == d.width // 2 - 2, what='dialog in its column')
    return dialog

@test()
def restart_tiled_transient(d):
    """A transient tiled by hand stays beside its owner across handover."""
    owner = d.win('owner')
    dialog = tile_dialog(d, f'transient={owner.id}')
    before = [d.geometry(w.id) for w in (owner, dialog)]
    old = program(d)
    d.wm.send_signal(signal.SIGUSR1)
    d.until(lambda: not os.path.exists(f'/proc/{old}') and d.listening(), 10, 'restarted')
    eq(client(d, 'dialog')['floating'], False)
    eq([d.geometry(w.id) for w in (owner, dialog)], before)

@test(args=['--persist'])
def session_tiled_dialog(d):
    """An application's dialog type must not undo saved tiling on relaunch."""
    owner = d.win('owner')
    dialog = tile_dialog(d, 'dialog')
    before = {w.name: d.geometry(w.id) for w in (owner, dialog)}
    owner.say(f'save {HERE / "win"} stay name=owner')
    dialog.say(f'save {HERE / "win"} stay name=dialog dialog')
    d.until(lambda: len(list(d.runtime.glob('*/*/*.save'))) == 2, what='both saved')
    eq(d.quit(), 0)
    d.start()
    d.until(lambda: len(d.managed()) == 2, what='both restored')
    clients = d.rq('clients/list')['clients']
    eq([c['title'] for c in clients if c['floating']], [])
    d.until(lambda: {c['title']: d.geometry(int(c['win'], 16)) for c in clients} == before,
            what='both returned to their columns')

@test(args=['--persist'])
def swap_saves(d):
    """A multi-tag window can acquire a different leftmost tag after a swap."""
    for _ in range(2):
        d.rq('tag/create', select=False)
    w = d.win('a')
    d.rq('client/tag', window=hex(w.id), index=1, mode='add')
    w.say(f'save {HERE / "win"} stay name=a')
    def saved(tag):
        return list(d.runtime.glob(f'*/{tag}/*.save'))
    def saved_with_mask(tag, mask):
        try:
            paths = saved(tag)
            return paths and f'tags={mask}' in paths[0].read_text().splitlines()
        except FileNotFoundError:  # the directory moved between listing and reading
            return False
    d.until(lambda: saved(1), what='window saved on first tag')
    d.key('alt+e')  # swap first and last
    d.until(lambda: saved(2), what='window saved on new leftmost tag')
    eq([len(saved(i)) for i in (1, 2, 3)], [0, 1, 0])
    d.rq('tag/create', index=1, select=False)
    d.until(lambda: saved_with_mask(3, 12), what='tag inserted')
    d.rq('tag/delete', index=2, force=True, select=False)
    d.until(lambda: saved_with_mask(3, 4), what='leftmost tag removed')
    eq(len(saved('*')), 1)

@test()
def edit(d):
    """An edit is in effect without a restart; a broken one changes nothing."""
    d.win('a'); d.win('b'); p = d.runtime / 'program'; f = p / 'changeable/config.cbang'; text = f.read_text(); old = program(d); before = snapshot(d)
    corner = d.windows['b'].id; g = d.geometry(corner)
    eq(hex(int(d.shot()[g[1], g[0]])), '0x1d9bf0', 'the border')
    f.write_text(text.replace('const int BLUE = 0x1d9bf0;', 'const int BLUE = 0xff0000;')); t = time.time()
    r = subprocess.run(['cbang', 'apply', str(p)], capture_output=True, text=True); took = time.time() - t; eq(r.returncode, 0, r.stdout + r.stderr); settle(d)
    eq(hex(int(d.shot()[g[1], g[0]])), '0xff0000', 'the border after the edit'); same(before, snapshot(d))
    f.write_text(text.replace("try key(ALT, 'j', DO_FOCUS_NEXT", "try key(ALT, 'y', DO_FOCUS_NEXT")); eq(subprocess.run(['cbang', 'apply', str(p)], capture_output=True).returncode, 0); settle(d)
    d.key('alt+j'); settle(d); eq(d.focused(), 'b', 'the old key'); d.key('alt+y'); settle(d); eq(d.focused(), 'a', 'the new key')
    f.write_text(text + '\nvoid broken( {'); assert subprocess.run(['cbang', 'apply', str(p)], capture_output=True).returncode; d.key('alt+y'); settle(d); eq(d.focused(), 'b')
    eq(program(d), old, 'the same process'); return f'applied in {took:.1f} s'

def cbwm(d, *a, **k):
    r = subprocess.run([CBWM, *a], env={**d.env, **k}, capture_output=True, text=True); return r.returncode, r.stdout + r.stderr

@test()
def commands(d):
    """cbwm apply brings the source in, or goes back if its code fails; cbwm undo; cbwm restart."""
    d.win('a'); d.win('b'); src = d.dir / 'src'; shutil.copytree(PROGRAM, src, ignore=shutil.ignore_patterns('data')); f = src / 'changeable/config.cbang'; text = f.read_text(); me = {'CBWM_PROGRAM': str(src)}
    border = lambda: (settle(d, .2), hex(int(d.shot()[(lambda g: (g[1], g[0]))(d.geometry(d.windows['b'].id))])))[1]
    f.write_text(text.replace('BLUE = 0x1d9bf0', 'BLUE = 0xff0000')); r = cbwm(d, 'apply', **me); eq(r[0], 0, r[1]); eq(border(), '0xff0000', 'applied')
    f.write_text(text + 'void broken( {'); assert cbwm(d, 'apply', **me)[0]; eq(border(), '0xff0000', 'after one that does not compile')
    r = cbwm(d, 'undo', **me); eq(r[0], 0, r[1]); eq(border(), '0x1d9bf0', 'undone'); old = program(d)
    eq(cbwm(d, 'restart'), (0, '')); d.until(lambda: not os.path.exists(f'/proc/{old}') and d.listening(), 10, 'it is back'); settle(d); eq(border(), '0x1d9bf0'); eq(d.wm.poll(), None)
    assert 'managing windows' in cbwm(d, 'log')[1]; assert cbwm(d, 'nonsense')[0]

@test()
def failing(d):
    """cbwm apply of code that fails at once goes back by itself."""
    d.win('a'); src = d.dir / 'src'; shutil.copytree(PROGRAM, src, ignore=shutil.ignore_patterns('data')); f = src / 'changeable/main.cbang'; me = {'CBWM_PROGRAM': str(src)}
    f.write_text(f.read_text().replace('    now = time_us() / 1000L;', '    now = time_us() / 1000L; int zz[2]; int at = 2 + count(Client); try zz[at] = 1;')); r = cbwm(d, 'apply', **me); assert r[0] and 'going back' in r[1], r
    d.win('b'); settle(d); eq(d.focused(), 'b'); d.key('alt+j'); settle(d); eq(d.focused(), 'a')

@test()
def recovery_idle(d):
    """After two early crashes the starter should still sleep between requests."""
    for _ in range(2):
        old = program(d)
        os.kill(old, signal.SIGKILL)
        d.until(lambda: not os.path.exists(f'/proc/{old}') and d.listening(), 10, 'it is back')
    # Let the ten-second deadline for saving a good build pass.
    time.sleep(10.2)
    assert d.listening()
    stat = pathlib.Path(f'/proc/{d.wm.pid}/stat')
    d.until(lambda: stat.read_text().split()[2] == 'S', 1, 'the starter sleeps')

@test()
def broken_start(d):
    """A source that does not compile or crashes at start: the last one that worked is used."""
    d.win('a'); d.until(lambda: (d.runtime / 'good/changeable/main.cbang').exists(), 15, 'the source is remembered'); f = d.runtime / 'program/changeable/main.cbang'; f.write_text(f.read_text() + 'void broken( {')
    old = program(d); os.kill(old, 9); t = time.time(); d.until(lambda: not os.path.exists(f'/proc/{old}') and d.listening(), 20, 'it is back'); settle(d); eq(len(d.managed()), 1); d.key('alt+o'); settle(d); eq(len(tags(d)), 2); return f'back in {time.time() - t:.1f} s'

@test()
def broken(d):
    """Code that fails or never ends must not take the desktop down."""
    furnish(d); a = snapshot(d); p = d.runtime / 'program'; f = p / 'changeable/focus.cbang'; text = f.read_text()
    apply = lambda s: (f.write_text(s), eq(subprocess.run(['cbang', 'apply', str(p)], capture_output=True).returncode, 0, 'apply'))
    head = re.search(r'void focus\(Client@ \w+\) \{\n', text).group(0)
    apply(text.replace(head, head + '    int zz[3]; int at = 3 + count(Client); try zz[at] = 1;\n'))
    for k in ('alt+j', 'alt+2', 'alt+1', 'alt+Return'): d.key(k); time.sleep(.05)
    assert d.listening(); apply(text); settle(d)
    d.key('alt+1'); settle(d); d.key('alt+j'); settle(d); s = d.state(); eq(sorted(c['win'] for c in s['clients']), sorted(c['win'] for c in a[0]['clients'])); assert s['focus'] in 'abc'
    d.key('alt+2'); settle(d); eq(d.state()['monitors'][0]['selectedTags'], 2)

@test()
def endless(d):
    """Code that never ends."""
    furnish(d); a = snapshot(d); p = d.runtime / 'program'; f = p / 'changeable/focus.cbang'; text = f.read_text(); old = program(d)
    head = re.search(r'void focus\(Client@ \w+\) \{\n', text).group(0)
    f.write_text(text.replace(head, head + '    int n = 0; while (n >= 0) { n = (n + 1) & 1023; }\n')); eq(subprocess.run(['cbang', 'apply', str(p)], capture_output=True).returncode, 0, 'apply')
    for k in ('alt+j', 'alt+2', 'alt+j', 'alt+1'): d.key(k); time.sleep(.2)
    assert 'OutOfBudget' in d.log(); f.write_text(text); eq(subprocess.run(['cbang', 'apply', str(p)], capture_output=True).returncode, 0, 'apply'); settle(d)
    d.key('alt+2'); settle(d); d.key('alt+1'); settle(d); s = d.state(); eq(s['monitors'][0]['selectedTags'], 1, 'keys work'); eq(program(d), old, 'the same process')
    eq({c['win']: (c['tags'], c['floating'], c['fullscreen']) for c in s['clients']}, {c['win']: (c['tags'], c['floating'], c['fullscreen']) for c in a[0]['clients']})

def dwms_session(s):
    d = s.dir / 'home/.runtime/dwm/0x0+960+600/2'; d.mkdir(parents=True)
    (d / 'win-99999999.save').write_text(f"{HERE / 'win'} stay name=old title=old\ntile_pos=0\nstack_pos=0\ntags=2\nisfloating=0\nisfullscreen=0\nx=0\ny=15\nw=958\nh=583\nfocused=1\nmon=0\n")

@test(main=True, args=['--persist'], prepare=dwms_session)
def first_start(d):
    """The first start as the main desktop: dwm's session is taken over, and X asks for its password."""
    assert subprocess.run(['xprop', '-root'], env={**d.env, 'XAUTHORITY': '/dev/null'}, capture_output=True).returncode, 'X lets anyone in'
    d.until(lambda: len(d.managed()) == 1, 8, "dwm's saved window is back"); c = d.rq('clients/list')['clients'][0]; eq((c['title'], c['tags']), ('old', 2)); eq(len(tags(d)), 2)
    eq(os.readlink(d.dir / 'home/.runtime/dwm'), 'cbwm'); assert (d.dir / 'home/.runtime/cbwm-backup/0x0+960+600/2').is_dir() and (d.runtime / 'program/changeable/main.cbang').exists()
    d.windows['old'] = None; d.windows.clear(); d.win('a'); d.key('alt+o'); settle(d); eq(len(tags(d)), 3); eq(d.quit(), 0)

def bar_terminal(d):
    eq(d.quit(), 0)
    # The adjacent status binding launches a terminal. Use a stand-in.
    terminal = d.dir / 'st'
    marker = d.dir / 'launched'
    terminal.write_text(f'#!/bin/sh\n: > "{marker}"\n')
    terminal.chmod(0o700)
    d.env['PATH'] = str(d.dir) + ':' + d.env['PATH']
    d.start()
    return marker

@test(screens=('1500x500',), xinerama=False)
def bar_crossing(d):
    """A click that crosses monitors acts on the bar visible before the crossing."""
    marker = bar_terminal(d)
    split_screen(d)
    d.win('first')
    d.win('second')
    d.move(300, 5)
    d.key('alt+period')
    d.move(1100, 5)
    d.until(lambda: d.focused() == 'root', what='empty monitor selected')
    d.until(lambda: np.all(d.shot()[:12, 760:800] == 0x00050f), what='status moved away')
    # Deliver the crossing and the click before the next bar repaint.
    pid = program(d)
    os.kill(pid, signal.SIGSTOP)
    try:
        stat = pathlib.Path(f'/proc/{pid}/stat')
        d.until(lambda: stat.read_text().split()[2] == 'T', what='WM paused')
        xtest.fake_input(d.d, X.MotionNotify, x=795, y=5)
        xtest.fake_input(d.d, X.ButtonPress, 2)
        xtest.fake_input(d.d, X.ButtonRelease, 2)
        d.d.sync()
    finally:
        os.kill(pid, signal.SIGCONT)
    d.until(lambda: d.focused() == 'first' or marker.exists(), what='title click')
    eq(marker.exists(), False, 'terminal launched on an inactive title')
    eq(d.focused(), 'first')
    d.click(795, 5, 2)
    d.until(marker.exists, what='status available after repaint')

@test()
def bar_boundary(d):
    """Middle-clicking the last pixel of the title still zooms the window."""
    marker = bar_terminal(d)
    d.win('first')
    d.win('second')
    d.until(lambda: d.focused() == 'second', what='second focused')
    d.until(lambda: d.shot()[0, d.width // 2] == 0x1d9bf0, what='title painted')
    edge = int(np.flatnonzero(d.shot()[0] == 0x1d9bf0)[-1]) + 1
    d.click(edge - 1, 5, 2)
    d.until(lambda: d.focused() == 'first' or marker.exists(), what='title click')
    eq(marker.exists(), False, 'terminal launched from title')
    eq(d.focused(), 'first')
    d.click(edge, 5, 2)
    d.until(marker.exists, what='terminal launched from status')

@test()
def keyboard_layout(d):
    """Alt+j follows a replacement XKB map, including a switch back."""
    first = d.win('first')
    d.win('second')
    for variant, target in (('dvorak', 'first'), ('', 'second')):
        subprocess.run(['setxkbmap', '-layout', 'us', '-variant', variant], env=d.env, check=True)
        keys = d.d.get_keyboard_mapping(8, 248)
        code = next(i + 8 for i, row in enumerate(keys) if row[0] == ord('j'))
        # Wait for a round trip through the WM after the mapping change.
        title = variant or 'original'
        first.say('title ' + title)
        d.until(lambda: client(d, 'first')['title'] == title, what='new title')
        d.hold('alt')
        xtest.fake_input(d.d, X.KeyPress, code)
        xtest.fake_input(d.d, X.KeyRelease, code)
        d.release('alt')
        d.until(lambda: d.focused() == target, 2, 'Alt+j on ' + title)

# --- the keyboard lock ---------------------------------------------------------------

@test()
def lock(d):
    """alt+ctrl+space gives every key to one window."""
    d.key('alt+o'); d.key('alt+1'); a, b = d.win('a'), d.win('b'); settle(d); eq(d.focused(), 'b')
    d.key('alt+ctrl+space'); settle(d); g = d.geometry(b.id); eq(hex(int(d.shot()[g[1], g[0]])), '0xb18dff', 'the border of a locked window')
    b.heard(); d.key('alt+j'); d.key('alt+2'); settle(d); eq(d.focused(), 'b', 'focus'); eq(d.state()['monitors'][0]['selectedTags'], 1)
    eq(sum(l.startswith('key') for l in b.heard()) >= 2, True, 'the window got the keys')
    g = d.geometry(a.id); d.move(g[0] + 50, g[1] + 50); settle(d); eq(d.focused(), 'b', 'focus while pointing elsewhere')
    d.click(g[0] + 50, g[1] + 50); settle(d); eq(d.focused(), 'b', 'focus after a click elsewhere')
    d.win('c'); settle(d); eq(d.focused(), 'b', 'focus after a new window')
    d.key('alt+ctrl+space'); settle(d); d.key('alt+j'); settle(d); assert d.focused() != 'b'
    d.key('alt+ctrl+space'); settle(d); locked = d.focused(); d.drop(locked); settle(d); d.key('alt+2'); settle(d)
    eq(d.state()['monitors'][0]['selectedTags'], 2, 'keys work after the locked window closed')

@test()
def lock_restart(d):
    """The lock outlives a new program."""
    d.win('a'); d.win('b'); d.key('alt+ctrl+space'); settle(d); old = program(d); os.kill(old, 9); d.until(d.listening, 10); time.sleep(.3); d.until(d.listening, 10); settle(d)
    d.key('alt+j'); settle(d); eq(d.focused(), 'b'); d.key('alt+ctrl+space'); settle(d); d.key('alt+j'); settle(d); eq(d.focused(), 'a')

# --- the mouse ------------------------------------------------------------------------

@test()
def drag_timestamp(d):
    """A drag can start in either half of the X server's 32-bit millisecond clock."""
    w = d.win('a', 'dialog', 'size=300x200', 'at=100,100')
    d.move(150, 150)
    d.hold('alt')
    d.press(1)
    try:
        # Let the grab reply arrive before sending motion with a chosen timestamp.
        w.say('title grabbed')
        d.until(lambda: client(d, 'a')['title'] == 'grabbed', 2, 'grab processed')
        for stamp, pos in ((0x80000010, 200), (0xfffffff0, 250), (0x20, 300)):
            event = protocol.event.MotionNotify(
                time=stamp, root=d.root, window=d.root, child=X.NONE,
                root_x=pos, root_y=pos, event_x=pos, event_y=pos,
                state=X.Button1Mask | X.Mod1Mask, same_screen=1, detail=0)
            d.root.send_event(event, event_mask=X.PointerMotionMask)
            d.d.sync()
            d.until(lambda: d.geometry(w.id)[:2] == (pos - 50, pos - 50),
                    2, f'drag moved at {stamp:#x}')
    finally:
        d.lift(1)
        d.release('alt')

@test()
def drag_scroll(d):
    """An incidental wheel tick while moving a window does not release the drag."""
    w = d.win('a', 'dialog', 'size=300x200', 'at=100,100')
    d.move(150, 150)
    d.hold('alt')
    d.press(1)
    try:
        w.say('title grabbed')
        d.until(lambda: client(d, 'a')['title'] == 'grabbed', 2, 'grab processed')
        d.move(200, 200)
        d.until(lambda: d.geometry(w.id)[:2] == (150, 150), 2, 'drag started')
        for button, pos in ((4, 250), (5, 300), (3, 350)):
            d.press(button)
            d.lift(button)
            def moved():
                d.move(pos, pos)
                return d.geometry(w.id)[:2] == (pos - 50, pos - 50)
            d.until(moved, 2, f'drag continued after button {button}')
    finally:
        d.lift(1)
        d.release('alt')
    d.move(400, 400)
    w.say('title released')
    d.until(lambda: client(d, 'a')['title'] == 'released', 2, 'release processed')
    eq(d.geometry(w.id)[:2], (300, 300), 'drag finished on button 1 release')

@test()
def quick_click(d):
    """alt+click without a pause must not leave the window stuck to the pointer."""
    a = d.win('a', 'dialog', 'size=300x200', 'at=100,100'); d.win('b', 'dialog', 'size=300x200', 'at=500,100'); settle(d)
    for i in range(20):
        g = d.geometry((a if i % 2 else d.windows['b']).id); x, y = g[0] + 50, g[1] + 50
        xtest.fake_input(d.d, X.MotionNotify, x=x, y=y); d.hold('alt'); xtest.fake_input(d.d, X.ButtonPress, 1); xtest.fake_input(d.d, X.ButtonRelease, 1); d.release('alt'); time.sleep(.05)
        d.move(x + 30, y + 90); time.sleep(.05); eq(d.geometry((a if i % 2 else d.windows['b']).id), g, f'the window after click {i}'); d.move(940, 590); time.sleep(.03)
    d.move(150, 150); d.hold('alt'); d.press(1); time.sleep(.1); d.move(250, 250); time.sleep(.1); d.lift(1); d.release('alt'); time.sleep(.1); eq(d.geometry(a.id)[:2], (200, 200), 'a real drag')

# --- windows that are special --------------------------------------------------------

def remove_property(d, app, atom):
    w = d.d.create_resource_object('window', app.id)
    w.delete_property(atom)
    w.set_wm_name('ready')
    d.d.sync()
    d.until(lambda: client(d, app.name)['title'] == 'ready', 2, 'property changes processed')

@test()
def withdrawn_hints(d):
    """A dialog that removes its input hint accepts direct focus again."""
    owner = d.win('owner')
    dialog = d.win('dialog', f'transient={owner.id}', 'noinput')
    eq(client(d, 'dialog')['neverFocus'], True)
    d.until(lambda: d.focused() == 'owner', 2, 'owner focused')
    remove_property(d, dialog, Xatom.WM_HINTS)
    d.rq('client/focus', window=hex(dialog.id))
    eq(client(d, 'dialog')['neverFocus'], False)
    d.until(lambda: d.focused() == 'dialog', 2, 'dialog accepted keyboard focus')

@test()
def withdrawn_protocols(d):
    """A no-input dialog that drops WM_TAKE_FOCUS cannot take focus."""
    owner = d.win('owner')
    dialog = d.win('dialog', f'transient={owner.id}', 'noinput', 'takefocus')
    d.rq('client/focus', window=hex(owner.id))
    remove_property(d, dialog, d.atom('WM_PROTOCOLS'))
    d.rq('client/focus', window=hex(dialog.id))
    eq(client(d, 'owner')['focused'], True)
    eq(d.prop(d.root, '_NET_ACTIVE_WINDOW')[0], owner.id)

@test()
def withdrawn_urgency(d):
    """Focusing a window must not put withdrawn WM_HINTS back."""
    app = d.win('app')
    d.win('editor')
    app.say('activate')
    d.until(lambda: d.prop(app.id, 'WM_HINTS')[0] & 256, 2, 'attention requested')
    eq(d.focused(), 'editor')
    remove_property(d, app, Xatom.WM_HINTS)
    d.rq('client/focus', window=hex(app.id))
    d.until(lambda: d.focused() == 'app', 2, 'app focused')
    eq(d.prop(app.id, 'WM_HINTS'), None)

@test()
def activate_on_map(d):
    """A hidden transient may ask for attention immediately after mapping."""
    owner = d.win('owner')
    d.rq('tag/create')
    editor = d.win('editor')
    dialog = d.win('dialog', f'transient={owner.id}', 'activate')
    eq(client(d, 'dialog')['tags'], client(d, 'owner')['tags'])
    eq(client(d, 'dialog')['visible'], False)
    d.until(lambda: d.prop(dialog.id, 'WM_HINTS')[0] & 256, 2, 'dialog flagged urgent')
    eq(d.focused(), 'editor')
    eq(d.prop(d.root, '_NET_ACTIVE_WINDOW')[0], editor.id)
    d.rq('tag/view', index=0)
    d.until(lambda: d.focused() == 'dialog', 2, 'dialog focused')
    eq(d.prop(dialog.id, 'WM_HINTS')[0] & 256, 0)
    d.drop('dialog')
    d.until(lambda: d.focused() == 'owner', 2, 'focus back with owner')

@test()
def widget(d):
    """A widget is on every workspace, above, never focused, and occupies none."""
    d.win('a'); w = d.win('w', 'widget', 'size=200x100', 'at=300,200'); settle(d); eq(d.focused(), 'a')
    for k in ('alt+o', 'alt+shift+o', 'alt+1'):
        d.key(k); settle(d); s = d.state(); assert s['geometry']['w'][5] and s['geometry']['w'][0] != 'off', (k, s['geometry'])
    eq([t['occupied'] for t in tags(d)], [1, 0, 0]); d.win('b'); settle(d); eq(d.state()['stacking'][-1], 'w'); eq(d.shot()[250, 400], 0x203040)
    d.key('alt+d'); settle(d); eq(len(tags(d)), 2); eq('w' in d.state()['geometry'] and d.state()['geometry']['w'][5], True)
    d.move(400, 250); settle(d); assert d.focused() != 'w'

@test()
def started_by(d):
    """A program that had waited to be used: its window goes where whoever asked for it wants it, and is closed by its own process."""
    agent = {'DWM_AI_TAG': '1', 'DWM_AI_TOKEN': 't9', 'DWM_AI_LABEL': 'agent t9', 'DWM_AI_POLICY': 'autodelete-pristine'}
    d.win('a'); asked = spawn(['sleep', '60'], env={**d.env, **agent}); plain = spawn(['sleep', '60'], env=d.env)
    d.win('s', f'startedby={asked.pid}'); settle(d); eq([(t['occupied'] != 0, t.get('label') or '') for t in tags(d)][-1][0], True); eq(len(tags(d)), 2, 'a workspace of its own'); eq(client(d, 's')['pid'], d.windows['s'].p.pid)
    old = d.env; d.env = {**old, **agent}; d.win('p', f'startedby={plain.pid}'); d.env = old; settle(d); eq(len(tags(d)), 2, 'what the waiting one was started with does not count')
    eq(client(d, 'p')['tags'], client(d, 'a')['tags']); d.drop('s'); settle(d); eq(len(tags(d)), 1, 'gone with its window')
    asked.kill(); plain.kill()

@test()
def override(d):
    """Windows that place themselves (menus) stay above, whatever is raised."""
    d.win('a'); m = d.win('m', 'override', 'size=200x100', 'at=300,200', managed=False); settle(d); d.win('b'); d.win('f', 'dialog', 'size=500x400', 'at=250,150'); settle(d)
    eq(d.shot()[250, 400], 0x203040); order = [d.names().get(w.id) for w in d.root.query_tree().children]; assert order.index('m') > order.index('f'), order
    d.win('g', 'fullscreen'); settle(d); order = [d.names().get(w.id) for w in d.root.query_tree().children]; assert order.index('m') > order.index('g'), order

@test()
def show(d):
    """Showing a window over IPC without focus leaves the focus alone."""
    d.win('a'); d.key('alt+o'); d.win('b'); d.win('c'); settle(d); f = d.focused(); d.rq('client/show', window=hex(d.windows['b'].id), focus=False); settle(d); eq(d.focused(), f)
    t = d.rq('session/prepare', window=hex(d.windows['a'].id)); settle(d); eq(d.focused(), 'a'); d.rq('session/restore', restoreToken=t['restoreToken']); settle(d); eq(d.focused(), f)

@test()
def delete_selected(d):
    """Clients that lose their last tag accompany the view chosen by force deletion."""
    d.rq('tag/create')
    d.rq('tag/create')
    w = d.win('a')
    d.rq('tag/delete', index=2, force=True)
    eq(client(d, 'a')['tags'], client(d, 'a')['selectedTags'])
    d.until(lambda: d.focused() == 'a' and d.geometry(w.id)[0] == 0, what='still visible and focused')

@test()
def delete_into_agent(d):
    """An unrelated client reassigned by forced deletion makes an agent tag ordinary."""
    d.agent('helper', 'temp')
    d.rq('tag/create', index=2)
    d.win('user')
    d.rq('tag/delete', index=2, force=True)
    eq(tags(d)[1]['aiManaged'], False)
    d.drop('helper')
    d.drop('user')
    eq(len(tags(d)), 2)

@test(screens=('800x500', '700x450'))
def lock_workspaces(d):
    """Creating a workspace on another monitor must not move focus off a locked window."""
    d.rq('tag/view', monitor=0, index=0)
    d.win('locked')
    d.key('alt+ctrl+space')
    d.until(lambda: not d.ask('tag/view', monitor=0, index=0)['ok'], what='lock active')
    create = d.ask('tag/create', monitor=1)
    eq([m['focused'] for m in d.rq('monitors/list')['monitors']], [True, False])
    eq(d.focused(), 'locked')
    eq(create['ok'], False)
    d.rq('tag/create', monitor=1, select=False)
    eq(d.ask('tag/delete', monitor=1, index=1)['ok'], False)
    d.rq('tag/delete', monitor=1, index=1, select=False)
    eq(d.focused(), 'locked')

@test()
def follow_visible(d):
    """Following a hidden client onto the current tag must also put it on screen."""
    w = d.win('a')
    d.rq('tag/create')
    d.win('b')
    d.until(lambda: d.geometry(w.id)[0] < 0, what='first window hidden')
    d.rq('client/tag', window=hex(w.id), index=1, follow=True)
    d.until(lambda: d.focused() == 'a', what='followed window has focus')
    w.say('title followed')
    d.until(lambda: client(d, 'a')['title'] == 'followed', what='retag processed')
    eq(d.geometry(w.id)[0:3:2], (d.width // 2, d.width // 2 - 2))
    eq(d.geometry(d.windows['b'].id)[2], d.width // 2 - 2)

@test()
def restore_view(d):
    """The view saved by session/prepare follows logical tags through workspace edits."""
    target = d.win('target')
    d.rq('tag/create')
    d.rq('tag/create')
    d.win('home')
    d.rq('tag/view', index=1, mode='add')
    selected = lambda: {t['id'] for t in tags(d) if t['selected']}
    home = selected()

    for edit in ('insert', 'delete', 'swap'):
        token = d.rq('session/prepare', window=hex(target.id))['restoreToken']
        if edit == 'insert':
            d.rq('tag/create', index=0, select=False)
        elif edit == 'delete':
            d.rq('tag/delete', index=0, select=False)
        else:
            d.key('alt+shift+e')
            d.until(lambda: client(d, 'target')['tags'] == 2, what='swapped tags')
        d.rq('session/restore', restoreToken=token)
        eq(selected(), home, edit)
        d.until(lambda: d.focused() == 'home', what='focus returned home')

@test(screens=('1500x500',), xinerama=False)
def screens(d):
    """A second screen is plugged in and out: its windows move over."""
    x = lambda *a: (subprocess.run(['xrandr', *a], env=d.env, capture_output=True), settle(d, .5))
    x('--setmonitor', 'A', '800/200x500/120+0+0', 'default'); x('--setmonitor', 'B', '700/200x450/120+800+0', 'none')
    eq([tuple(m['screen'].values()) for m in d.rq('monitors/list')['monitors']], [(0, 0, 800, 500), (800, 0, 700, 450)])
    d.win('a'); d.key('alt+period'); settle(d); d.win('b'); d.win('f', 'fullscreen'); settle(d); eq((client(d, 'b')['monitor'], client(d, 'f')['geometry']['w']), (1, 700))
    x('--delmonitor', 'B'); eq({c['title']: c['monitor'] for c in d.rq('clients/list')['clients']}, {'a': 0, 'b': 0, 'f': 0}); d.key('alt+j'); settle(d)
    x('--setmonitor', 'B', '700/200x450/120+800+0', 'none'); eq(len(d.rq('monitors/list')['monitors']), 2); d.key('alt+shift+period'); settle(d); eq(sum(c['monitor'] for c in d.rq('clients/list')['clients']), 1)

# --- fullscreen ----------------------------------------------------------------------

def wait_geometry(d, w, expected):
    # IPC may report the new state before the X server has received the resize.
    d.until(lambda: d.geometry(w.id) == expected, what=f'{w.name} at {expected}')

@test(screens=('1500x950',), xinerama=False)
def configure_transient(d):
    """A transient can move within an offset monitor using root coordinates."""
    for name, where, output in [('A', '800/200x500/120+0+0', 'default'), ('B', '700/200x450/120+800+500', 'none')]:
        subprocess.run(['xrandr', '--setmonitor', name, where, output], env=d.env, capture_output=True, check=True)
    d.until(lambda: len(d.rq('monitors/list')['monitors']) == 2, what='second monitor')
    d.rq('tag/view', monitor=1, index=0)
    owner = d.win('owner')
    prompt = d.win('prompt', f'transient={owner.id}', 'at=920,610', 'size=300x200')
    wait_geometry(d, prompt, (920, 610, 300, 200, 1, True))
    # The requested size fits here, even though the previous size would not.
    prompt.say('configure 1300 830 180 100')
    wait_geometry(d, prompt, (1300, 830, 180, 100, 1, True))
    # Only the axis outside this monitor needs the relative fallback.
    prompt.say('configure 955 140 200 120')
    wait_geometry(d, prompt, (955, 640, 200, 120, 1, True))
    prompt.say('configure 120 610 200 120')
    wait_geometry(d, prompt, (920, 610, 200, 120, 1, True))
    eq(client(d, 'prompt')['monitor'], 1)

@test()
def fullscreen_request(d):
    """A fullscreen client can request another size without actually leaving fullscreen."""
    w = d.win('f', 'dialog', 'at=100,80', 'size=310x210')
    before = (100, 80, 310, 210, 1, True)
    wait_geometry(d, w, before)
    w.say('full 1')
    w.say('configure 50 60 400 300')
    w.say('title resized')
    d.until(lambda: client(d, 'f')['title'] == 'resized', what='configure request processed')
    wait_geometry(d, w, (0, 0, d.width, d.height, 0, True))
    w.say('full 0')
    d.until(lambda: not client(d, 'f')['fullscreen'], what='left fullscreen')
    wait_geometry(d, w, before)

@test()
def fullscreen_dialog(d):
    """Dialogs and fixed-size windows that start fullscreen should still float afterwards."""
    for name, opts in [('dialog', ['dialog']), ('fixed', ['min=310x210', 'max=310x210'])]:
        w = d.win(name, *opts, 'fullscreen', 'at=100,80', 'size=310x210')
        wait_geometry(d, w, (0, 0, d.width, d.height, 0, True))
        w.say('full 0')
        d.until(lambda: not client(d, name)['fullscreen'], what='left fullscreen')
        eq(client(d, name)['floating'], True, name)
        wait_geometry(d, w, (100, 80, 310, 210, 1, True))

def split_screen(d):
    for name, where, output in [('A', '800/200x500/120+0+0', 'default'), ('B', '700/200x450/120+800+0', 'none')]:
        subprocess.run(['xrandr', '--setmonitor', name, where, output], env=d.env, capture_output=True, check=True)
    d.until(lambda: len(d.rq('monitors/list')['monitors']) == 2, what='second monitor')
    d.rq('tag/view', monitor=0, index=0)

@test(screens=('1500x500',), xinerama=False)
def fullscreen_send(d):
    """Sending a fullscreen window moves it to the destination screen."""
    split_screen(d)
    w = d.win('f', 'fullscreen')
    wait_geometry(d, w, (0, 0, 800, 500, 0, True))
    d.key('alt+shift+period')
    d.until(lambda: client(d, 'f')['monitor'] == 1, what='moved to second monitor')
    wait_geometry(d, w, (800, 0, 700, 450, 0, True))
    w.say('title moved')
    d.until(lambda: client(d, 'f')['title'] == 'moved', what='crossings processed')
    eq(d.focused(), 'f')

@test(screens=('1500x500',), xinerama=False)
def fullscreen_unplug(d):
    """A focused fullscreen window must not end up behind another one on unplug."""
    split_screen(d)
    d.move(1100, 200)
    d.rq('tag/view', monitor=1, index=0)
    b = d.win('b', 'fullscreen')
    wait_geometry(d, b, (800, 0, 700, 450, 0, True))
    d.rq('tag/view', monitor=0, index=0)
    a = d.win('a', 'fullscreen')
    wait_geometry(d, a, (0, 0, 800, 500, 0, True))
    d.key('alt+period')
    d.until(lambda: d.focused() == 'b', what='focused second screen')
    unplug_second(d)
    wait_geometry(d, b, (0, 0, 800, 500, 0, True))
    d.until(lambda: d.state()['stacking'][-1] == 'b', 2, 'focused window on top')
    eq(d.focused(), 'b')
    eq(d.prop(d.root, '_NET_ACTIVE_WINDOW')[0], b.id)

@test(screens=('1500x500',), xinerama=False)
def fullscreen_unplug_stack(d):
    """A tiled window behind the movie must not get the keyboard on unplug."""
    split_screen(d)
    d.move(1100, 200)
    d.rq('tag/view', monitor=1, index=0)
    d.win('tiled')
    movie = d.win('movie', 'fullscreen')
    wait_geometry(d, movie, (800, 0, 700, 450, 0, True))
    d.until(lambda: d.focused() == 'movie', what='fullscreen window focused')
    unplug_second(d)
    wait_geometry(d, movie, (0, 0, 800, 500, 0, True))
    eq(d.state()['stacking'][-1], 'movie')
    d.until(lambda: d.focused() == 'movie', 2, 'keyboard stays with fullscreen window')
    eq(d.prop(d.root, '_NET_ACTIVE_WINDOW')[0], movie.id)

@test(screens=('1500x500',), xinerama=False)
def fullscreen_unplug_dialog(d):
    """A tiled arrival cannot cover or take focus from a fullscreen app's dialog."""
    split_screen(d)
    d.rq('tag/view', monitor=1, index=0)
    d.win('tiled')
    d.move(150, 150)
    d.rq('tag/view', monitor=0, index=0)
    movie = d.win('movie', 'fullscreen')
    dialog = d.win('dialog', f'transient={movie.id}', 'size=300x200', 'at=100,100')
    wait_geometry(d, dialog, (100, 100, 300, 200, 1, True))
    d.until(lambda: d.focused() == 'dialog', what='dialog focused')
    unplug_second(d)
    wait_geometry(d, movie, (0, 0, 800, 500, 0, True))
    d.until(lambda: d.focused() == 'dialog', 2, 'dialog still focused')
    eq(d.state()['stacking'][-2:], ['movie', 'dialog'])
    d.drop('dialog')
    d.until(lambda: d.focused() == 'movie', 2, 'focus returns to movie')

@test(screens=('1500x500',), xinerama=False)
def fullscreen_unplug_tags(d):
    """The movie and the active tile end up on the same workspace after unplug."""
    split_screen(d)
    d.move(1100, 200)
    d.rq('tag/view', monitor=1, index=0)
    movie = d.win('movie', 'fullscreen')
    wait_geometry(d, movie, (800, 0, 700, 450, 0, True))
    d.rq('tag/create', monitor=1)
    d.win('tiled')
    eq(client(d, 'tiled')['tags'], 2)
    d.until(lambda: d.focused() == 'tiled', what='second workspace focused')
    unplug_second(d)
    wait_geometry(d, movie, (0, 0, 800, 500, 0, True))
    eq(client(d, 'tiled')['tags'], 1)
    eq(d.state()['stacking'][-1], 'movie')
    d.until(lambda: d.focused() == 'movie', 2, 'focus on visible fullscreen window')

@test(screens=('800x950',), xinerama=False)
def fullscreen_pointer(d):
    """The pointer may be over the top of a fullscreen window where the bar usually is."""
    def randr(*opts):
        subprocess.run(['xrandr', *opts], env=d.env, capture_output=True, check=True)
    randr('--setmonitor', 'A', '800/200x500/120+0+0', 'default')
    randr('--setmonitor', 'B', '700/200x450/120+50+500', 'none')
    d.until(lambda: len(d.rq('monitors/list')['monitors']) == 2, what='lower monitor')
    d.rq('tag/view', monitor=0, index=0)
    d.win('top', 'fullscreen')
    d.rq('tag/view', monitor=1, index=0)
    bottom = d.win('bottom', 'fullscreen')
    wait_geometry(d, bottom, (50, 500, 700, 450, 0, True))
    d.move(150, 505)
    d.key('alt+period')
    d.until(lambda: d.focused() == 'top', what='keyboard on upper monitor')
    # Present the resize as one change to the WM.
    pid = program(d)
    os.kill(pid, signal.SIGSTOP)
    try:
        randr('--delmonitor', 'B')
        randr('--setmonitor', 'B', '690/200x450/120+60+500', 'none')
    finally:
        os.kill(pid, signal.SIGCONT)
    wait_geometry(d, bottom, (60, 500, 690, 450, 0, True))
    eq(d.root.query_pointer().child.id, bottom.id)
    d.until(lambda: d.focused() == 'bottom', 2, 'focus follows pointer after resize')

@test(screens=('1500x500',), xinerama=False)
def fullscreen_hotplug(d):
    """A screen change must preserve the size and position to return to."""
    w = d.win('f', 'dialog', 'at=100,80', 'size=310x210')
    before = (100, 80, 310, 210, 1, True)
    wait_geometry(d, w, before)
    w.say('full 1')
    d.until(lambda: client(d, 'f')['fullscreen'], what='entered fullscreen')
    split_screen(d)
    wait_geometry(d, w, (0, 0, 800, 500, 0, True))
    w.say('full 0')
    d.until(lambda: not client(d, 'f')['fullscreen'], what='left fullscreen')
    wait_geometry(d, w, before)

@test(screens=('960x600',), xinerama=False)
def fullscreen_rotate(d):
    """A border alone on the rotated screen doesn't make a dialog visible."""
    edge = d.win('edge', 'dialog', 'at=598,120', 'size=300x200', 'fullscreen')
    w = d.win('dialog', 'dialog', 'at=599,120', 'size=300x200', 'fullscreen')
    wait_geometry(d, w, (0, 0, 960, 600, 0, True))
    subprocess.run(['xrandr', '-o', 'right'], env=d.env, capture_output=True, check=True)
    wait_geometry(d, w, (0, 0, 600, 960, 0, True))
    wait_geometry(d, edge, (0, 0, 600, 960, 0, True))
    edge.say('full 0')
    wait_geometry(d, edge, (598, 120, 300, 200, 1, True))  # one pixel of content remains
    w.say('full 0')
    wait_geometry(d, w, (298, 120, 300, 200, 1, True))

@test(args=['--persist'])
def fullscreen_save(d):
    """A saved session needs the window's place and layout before it went fullscreen."""
    for name, opts in [('float', ['dialog', 'at=110,80', 'size=300x200']), ('tile', [])]:
        w = d.win(name, *opts)
        d.until(lambda: d.geometry(w.id)[-1], what="mapped")
        before = d.geometry(w.id)[:4]
        w.say(f'save {HERE / "win"} stay name={name}')
        w.say('full 1')
        def saved_fullscreen():
            for path in d.runtime.glob('*/*/*.save'):
                command, *fields = path.read_text().splitlines()
                if command.endswith(f'name={name}') and 'isfullscreen=1' in fields:
                    return dict(field.split('=') for field in fields)
        saved = d.until(saved_fullscreen, what='saved fullscreen window')
        eq((int(saved['isfloating']), tuple(int(saved[k]) for k in 'xywh')), (bool(opts), before), name)

@test(screens=('800x950',), xinerama=False, args=['--persist'])
def session_negative_x(d):
    """A screen to the left of the root origin also has a saved session."""
    for name, where, output in [('A', '800/200x500/120+0+0', 'default'), ('B', '700/200x450/120+-50+500', 'none')]:
        subprocess.run(['xrandr', '--setmonitor', name, where, output], env=d.env, capture_output=True, check=True)
    d.until(lambda: len(d.rq('monitors/list')['monitors']) == 2, what='second monitor')
    d.rq('tag/create', monitor=1)
    w = d.win('movie', 'fullscreen')
    wait_geometry(d, w, (-50, 500, 700, 450, 0, True))
    w.say(f'save {HERE / "win"} stay name=movie')
    d.until(lambda: list(d.runtime.glob('-50x500+700+450/2/*.save')), what='saved on lower monitor')
    eq(d.quit(), 0)
    d.start()
    d.until(lambda: len(d.managed()) == 1, what='fullscreen window returned')
    c = d.rq('clients/list')['clients'][0]
    eq((c['monitor'], c['tags'], c['fullscreen']), (1, 2, True))
    d.rq('tag/view', monitor=1, index=1)
    d.until(lambda: d.geometry(int(c['win'], 16)) == (-50, 500, 700, 450, 0, True), what='restored geometry')

@test(screens=('1500x500',), xinerama=False, args=['--persist'])
def monitor_saves(d):
    """When a screen changes its geometry or disappears, no stale launch files remain."""
    saves = lambda: sorted(str(p.relative_to(d.runtime)) for p in d.runtime.glob('*/*/*.save'))
    a = d.win('a')
    a.say(f'save {HERE / "win"} stay name=a')
    d.until(lambda: len(saves()) == 1, what='first window saved')
    split_screen(d)
    d.until(lambda: any(p.startswith('0x0+800+500/') for p in saves()), what='saved at new geometry')
    eq(len(saves()), 1, 'after resizing')
    d.rq('tag/view', monitor=1, index=0)
    b = d.win('b')
    b.say(f'save {HERE / "win"} stay name=b')
    d.until(lambda: len(saves()) == 2, what='second window saved')
    unplug_second(d)
    d.until(lambda: sum(p.startswith('0x0+800+500/') for p in saves()) == 2, what='both now on first screen')
    eq(len(saves()), 2, 'after unplugging')

@test(screens=('1500x500',), xinerama=False, args=['--persist'])
def monitor_dock(d):
    """Undock two monitors just as a saved window moves from the last to the first."""
    for name, x, output in [('A', 0, 'default'), ('B', 500, 'none'), ('C', 1000, 'none')]:
        subprocess.run(['xrandr', '--setmonitor', name, f'500/120x500/120+{x}+0', output],
                       env=d.env, capture_output=True, check=True)
    d.until(lambda: len(d.rq('monitors/list')['monitors']) == 3, what='three monitors')
    d.rq('tag/view', monitor=2, index=0)
    w = d.win('a')
    w.say(f'save {HERE / "win"} stay name=a')
    d.until(lambda: list(d.runtime.glob('1000x0+500+500/*/*.save')), what='saved on last monitor')
    # Queue the move and both removals together, before the next session write.
    pid = program(d)
    os.kill(pid, signal.SIGSTOP)
    try:
        d.key('alt+shift+period')
        for name in ('B', 'C'):
            subprocess.run(['xrandr', '--delmonitor', name], env=d.env, capture_output=True, check=True)
    finally:
        os.kill(pid, signal.SIGCONT)
    d.until(lambda: len(d.rq('monitors/list')['monitors']) == 1, what='undocked')
    d.until(lambda: list(d.runtime.glob('0x0+500+500/*/*.save')), what='saved on first monitor')
    eq(len(list(d.runtime.glob('*/*/*.save'))), 1)

def unplug_second(d):
    subprocess.run(['xrandr', '--delmonitor', 'B'], env=d.env, capture_output=True, check=True)
    d.until(lambda: len(d.rq('monitors/list')['monitors']) == 1, what='monitor unplugged')

@test(screens=('1500x500',), xinerama=False)
def monitor_widget(d):
    """A widget moved by unplugging remains on every workspace of its new monitor."""
    split_screen(d)
    d.rq('tag/create', monitor=0)
    d.rq('tag/view', monitor=1, index=0)
    d.win('widget', 'widget')
    unplug_second(d)
    eq(client(d, 'widget')['tags'], 3)
    eq(client(d, 'widget')['visible'], True)

@test(screens=('1500x500',), xinerama=False, args=['--persist'])
def monitor_restored_tags(d):
    """A widget follows the extra workspaces restored for a familiar screen size."""
    (d.runtime / '0x0+800+500/2').mkdir(parents=True)
    d.win('widget', 'widget')
    split_screen(d)
    d.until(lambda: d.rq('monitors/list')['monitors'][0]['numTags'] == 2, what='restored second tag')
    d.rq('tag/view', monitor=0, index=1)
    eq(client(d, 'widget')['tags'], 3)
    eq(client(d, 'widget')['visible'], True)

@test(screens=('1500x500',), xinerama=False)
def monitor_agent(d):
    """A migrated user window makes its destination workspace ordinary."""
    split_screen(d)
    d.agent('helper', 'temp')
    d.agent('other', 'pristine')
    d.rq('tag/create', monitor=1)
    d.win('widget', 'widget')
    d.win('user')
    eq(client(d, 'user')['monitor'], 1)
    unplug_second(d)
    eq(client(d, 'user')['tags'], 2)
    eq([t['aiManaged'] for t in tags(d)[1:]], [False, True])
    d.drop('other')
    d.drop('user')
    d.drop('helper')
    eq(len(tags(d)), 2)

@test(screens=('1500x500',), xinerama=False)
def monitor_placement(d):
    """A migrated user window also takes ownership from a pending placement."""
    split_screen(d)
    p = d.rq('placement/prepare', monitor=0, create=True, index=1,
             lifecycle='delete-empty-pristine', timeoutMs=10000)
    d.rq('tag/create', monitor=1)
    d.win('user')
    user = client(d, 'user')
    eq((user['monitor'], user['tags']), (1, 2), 'before unplug')
    unplug_second(d)
    user = client(d, 'user')
    eq((user['monitor'], user['tags']), (0, 2), 'after unplug')
    status = d.rq('placement/status', placementToken=p['placementToken'])
    eq((status['lifecycle'], status['ownsTag']), ('keep', False))
    d.drop('user')
    d.rq('placement/cancel', placementToken=p['placementToken'])
    eq(tags(d)[1]['id'], p['tagId'])

@test(screens=('1500x500',), xinerama=False)
def monitor_pending(d):
    """Removing a monitor deletes its workspaces, including placement destinations."""
    split_screen(d)
    def prepare(monitor):
        return d.rq('placement/prepare', monitor=monitor, index=0, timeoutMs=10000)['placementToken']
    here, away = prepare(0), prepare(1)
    unplug_second(d)
    eq(d.rq('placement/status', placementToken=here)['state'], 'pending')
    eq(d.rq('placement/status', placementToken=away)['state'], 'failed')

@test(wm='COPY:' + CBWM, screens=('1500x500',), xinerama=False, args=['--persist'])
def restart_pending(d):
    """Only pending placements whose workspace vanished during restart fail."""
    split_screen(d)
    def prepare(monitor):
        return d.rq('placement/prepare', monitor=monitor, index=0, timeoutMs=60000)
    def status(p):
        return d.rq('placement/status', placementToken=p['placementToken'])
    here, away, canceled = prepare(0), prepare(1), prepare(1)
    d.rq('placement/cancel', placementToken=canceled['placementToken'])
    undock_during_restart(d)
    kept = status(here)
    eq((kept['state'], kept['tag']['id']), ('pending', here['tagId']))
    eq(status(canceled)['state'], 'canceled')
    lost = status(away)
    eq((lost['state'], lost['tagId'], lost['tag']), ('failed', away['tagId'], None))
    eq(lost['error'], 'destination workspace was deleted')

# --- the control socket: scripts that began as dwm's -------------------------------------

def script(name, *more, screens=('960x600',)):
    def f(d):
        a = {'--socket': d.ipc, '--display': f':{d.n}', '--client': str(HERE / 'ipc/client')}
        r = subprocess.run(['python3', str(HERE / f'ipc/{name}.py'), *(v for k in ('--socket', *more) for v in (k, a[k]))], env=d.env, capture_output=True, text=True, timeout=50)
        eq(r.returncode, 0, r.stdout + r.stderr)
    f.__name__ = name; test(screens=screens)(f)
script('transport'); script('placement_capacity'); script('placement_errors', '--display', '--client')
script('background_placement', '--display', '--client'); script('cross_monitor_placement', '--display', '--client', screens=('800x500', '700x450'))

@test()
def placement_under_pointer(d):
    """The map itself must not count as pointing at a new background window."""
    w = d.win('typing')
    d.move(200, 200)
    d.until(lambda: d.focused() == 'typing', 2, 'focus before placement')
    p = d.rq('placement/prepare', monitor=0, index=0, follow=False)
    new = d.agent('background', 'test', 'dialog', 'at=100,100', 'size=300x200',
                  DWM_PLACEMENT_TOKEN=p['placementToken'])
    d.until(lambda: getattr(d.root.query_pointer().child, 'id', None) == new.id, 2, 'dialog under the pointer')
    new.say('title mapped')
    d.until(lambda: client(d, 'background')['title'] == 'mapped', 2, 'map events processed')
    eq(d.focused(), 'typing', 'keyboard focus after map')
    eq(d.prop(d.root, '_NET_ACTIVE_WINDOW')[0], w.id)
    eq(d.rq('monitors/list')['monitors'][0]['selectedClient'], hex(w.id))
    d.move(600, 300)
    d.move(200, 200)
    d.until(lambda: d.focused() == 'background', 2, 'real pointer entry')

@test()
def placement_recovery(d):
    """Canceled and expired placements stay that way when the C! process is replaced."""
    def checkpoint():
        args = [CBANG, 'dump', str(d.runtime / 'program'), 'state_changed']
        d.until(lambda: 'state_changed = false' in subprocess.check_output(args, env=d.env, text=True),
                3, 'handover state sent to the starter')
    p = d.rq('placement/prepare', monitor=0, index=0, timeoutMs=60000)
    key = dict(placementToken=p['placementToken'])
    expires = d.rq('placement/prepare', monitor=0, index=0, timeoutMs=1500)
    expiring = dict(placementToken=expires['placementToken'])
    checkpoint()
    eq(d.rq('placement/cancel', **key)['placement']['state'], 'canceled')
    d.until(lambda: d.rq('placement/status', **expiring)['state'] == 'expired', 4, 'placement expired')
    checkpoint()
    old = program(d)
    os.kill(old, signal.SIGKILL)
    d.until(lambda: not os.path.exists(f'/proc/{old}') and d.listening(), 10, 'replacement ready')
    states = [d.rq('placement/status', **k)['state'] for k in (key, expiring)]
    eq(states, ['canceled', 'expired'], 'placements after recovery')

@test()
def placement_focus(d):
    """A background placement on the visible workspace cannot become the last focused window."""
    d.move(10, 5)
    d.win('other')
    d.win('typing')
    d.until(lambda: d.focused() == 'typing', 2, 'foreground focus')
    p = d.rq('placement/prepare', monitor=0, index=0, follow=False)
    placed = d.agent('background', 'test', DWM_PLACEMENT_TOKEN=p['placementToken'])
    eq(client(d, 'background')['placementToken'], p['placementToken'])
    eq(d.focused(), 'typing', 'after placement')
    d.drop('other')
    eq(d.rq('monitors/list')['monitors'][0]['selectedClient'], client(d, 'typing')['win'], 'after unrelated close')
    eq(d.focused(), 'typing', 'keyboard focus after unrelated close')
    d.rq('client/focus', window=hex(placed.id))
    d.until(lambda: d.focused() == 'background', 2, 'the placement can still be focused')

def retag_workspace(d, tiled=False):
    split_screen(d)
    d.move(100, 5)
    d.win('left')
    d.rq('tag/create', monitor=1, select=False)
    d.rq('tag/view', monitor=1, index=0)
    if tiled: return d.win('tiled')
    return d.win('front', 'dialog', 'at=890,60', 'size=450x330')

def retag_on_other_monitor(d, w):
    d.until(lambda: d.focused() == w.name, what='second monitor focused')
    d.key('alt+comma')
    d.until(lambda: d.focused() == 'left', what='keyboard on first monitor')
    d.rq('client/tag', window=hex(w.id), index=1, follow=False)
    d.rq('client/tag', window=hex(w.id), index=0, follow=False)
    eq(d.focused(), 'left')

@test(screens=('1500x500',), xinerama=False)
def retag_focus(d):
    """Retagging on the other monitor must keep its visible selection on return."""
    front = retag_workspace(d)
    editor = d.win('editor', 'dialog', 'at=920,100', 'size=250x160')
    retag_on_other_monitor(d, editor)
    eq(d.rq('monitors/list')['monitors'][1]['selectedClient'], hex(front.id))
    d.key('alt+period')
    d.until(lambda: d.focused() == 'front', 2, 'keyboard on visible window')
    eq(d.prop(d.root, '_NET_ACTIVE_WINDOW')[0], front.id)
    eq(d.state()['stacking'][-1], 'front')

@test(screens=('1500x500',), xinerama=False)
def retag_fullscreen(d):
    """A tile cannot be raised over a fullscreen window revealed on its monitor."""
    retag_workspace(d, tiled=True)
    movie = d.win('movie', 'fullscreen')
    retag_on_other_monitor(d, movie)
    wait_geometry(d, movie, (800, 0, 700, 450, 0, True))
    d.key('alt+period')
    d.until(lambda: d.focused() == 'movie', 2, 'keyboard on visible movie')
    eq(d.prop(d.root, '_NET_ACTIVE_WINDOW')[0], movie.id)
    eq(d.state()['stacking'][-1], 'movie')

@test(screens=('1500x500',), xinerama=False)
def placement_retag_focus(d):
    """Revealing a background placement cannot give it focus on an unrelated close."""
    front = retag_workspace(d)
    p = d.rq('placement/prepare', monitor=1, index=1, follow=False)
    editor = d.agent('editor', 'test', 'dialog', 'at=920,100', 'size=250x160',
                     DWM_PLACEMENT_TOKEN=p['placementToken'])
    eq(client(d, 'editor')['visible'], False)
    d.rq('client/tag', window=hex(editor.id), index=0, follow=False)
    wait_geometry(d, editor, (920, 100, 250, 160, 1, True))
    eq(d.focused(), 'front')
    d.drop('left')
    eq(d.rq('monitors/list')['monitors'][1]['selectedClient'], hex(front.id))
    eq(d.focused(), 'front')
    eq(d.prop(d.root, '_NET_ACTIVE_WINDOW')[0], front.id)
    eq(d.state()['stacking'][-1], 'front')

@test()
def placement_demotion(d):
    """An unrelated window makes a pending placement's workspace the user's to keep."""
    w = d.win('mine')
    for ending in ('cancel', 'expire'):
        p = d.rq('placement/prepare', monitor=0, create=True, index=1,
                 lifecycle='delete-empty-pristine', timeoutMs=1000 if ending == 'expire' else 10000)
        key = dict(placementToken=p['placementToken'])
        d.rq('client/tag', window=hex(w.id), index=1)
        status = d.rq('placement/status', **key)
        eq((status['lifecycle'], status['ownsTag']), ('keep', False))
        d.rq('client/tag', window=hex(w.id), index=0)
        if ending == 'cancel':
            d.rq('placement/cancel', **key)
        else:
            d.until(lambda: d.rq('placement/status', **key)['state'] == 'expired', 5, 'placement expires')
        eq([t['id'] for t in tags(d)[1:]], [p['tagId']], ending + ' after demotion')
        d.rq('tag/delete', monitor=0, index=1, select=False)

@test(screens=('800x500', '700x450'))
def screenshot_focus(d):
    """A root pointer grab must leave keyboard focus on the other monitor."""
    d.move(300, 200)
    d.win('a')
    d.until(lambda: d.focused() == 'a')
    d.key('alt+period')
    d.until(lambda: d.focused() == 'root')
    b = d.win('b')
    d.until(lambda: d.focused() == 'b')

    def check_focus(title):
        # Wait for the WM to process the preceding crossing.
        b.say('title ' + title)
        d.until(lambda: client(d, 'b')['title'] == title)
        eq(d.focused(), 'b', title)

    eq(d.root.grab_pointer(False, X.PointerMotionMask, X.GrabModeAsync,
                           X.GrabModeAsync, X.NONE, X.NONE, X.CurrentTime), X.GrabSuccess)
    try:
        check_focus('grabbed')
    finally:
        d.d.ungrab_pointer(X.CurrentTime)
        d.d.sync()
    check_focus('released')
    d.move(300, 5)
    d.until(lambda: d.focused() == 'a')

@test(screens=('800x500', '700x450'))
def hidden(d):
    """A window on another workspace stays out of sight, whatever it does to itself."""
    seen = lambda w: (lambda g: g[0] + g[2] > 0 and g[0] < d.width)(d.geometry(w.id))
    for k in (None, 'alt+period'):
        if k: d.key(k); time.sleep(.1)
        n = 'ab'[bool(k)]; w = d.win(n, 'dialog', 'size=200x100', 'at=50,50'); d.key('alt+o'); d.key('alt+2'); settle(d); eq(seen(w), False, 'to begin with')
        for line in ('full 1', 'full 0', 'configure 10 10 600 400', 'size 700 300', 'full 1', 'raise', 'hints 250 250 250 250', 'hints 0 0 0 0'):
            w.say(line); settle(d, .15); eq(seen(w), False, line)
        w.say('full 0'); w.say('size 333 222'); settle(d); d.key('alt+1'); settle(d); eq(seen(w), True); eq(d.geometry(w.id)[2:4], (333, 222), 'its size when shown'); d.key('alt+2')

# --- ending things -------------------------------------------------------------------

def start_closing(d):
    """Hold one test window open while the other confirms the deletion started."""
    waiting = d.win('waiting')
    os.kill(waiting.p.pid, signal.SIGSTOP)
    marker = d.win('marker')
    d.key('alt+d')
    d.until(marker.gone, what='deletion started')
    return waiting

@test()
def closing_last(d):
    """A pristine workspace can disappear while its neighbour is still closing."""
    d.agent('helper', 'temp')
    eq(len(tags(d)), 2)
    waiting = start_closing(d)
    d.drop('helper')
    os.kill(waiting.p.pid, signal.SIGCONT)
    d.until(lambda: not d.managed(), what='last window closed')
    eq(len(tags(d)), 1)
    eq(tags(d)[0]['selected'], True)

@test()
def closing_late(d):
    """A window opened after Alt+D was never asked to close."""
    d.rq('tag/create')
    d.rq('tag/create')
    waiting = start_closing(d)
    fresh = d.win('fresh')
    os.kill(waiting.p.pid, signal.SIGCONT)
    d.until(lambda: len(tags(d)) == 2, 8, 'workspace removed')
    eq(d.managed(), [fresh.id], 'new window survives')
    eq(client(d, 'fresh')['visible'], True)

@test()
def delete(d):
    """Deleting a workspace ends its windows; one that hangs is killed; nothing waits."""
    d.key('alt+o'); d.key('alt+o'); d.key('alt+2'); d.win('a'); d.win('s', 'stubborn'); os.kill(d.windows['s'].p.pid, signal.SIGSTOP); d.key('alt+3'); d.win('c')
    d.key('alt+2'); settle(d); t = time.time(); d.key('alt+d'); settle(d); eq(d.windows['a'].gone(), True, 'a is gone'); assert time.time() - t < 3
    d.key('alt+1'); time.sleep(.1); eq(d.state()['monitors'][0]['selectedTags'], 1, 'keys work meanwhile')
    d.until(lambda: d.windows['s'].gone(), 8, 's is killed'); took = time.time() - t; settle(d); eq(len(tags(d)), 2, 'workspaces')
    d.key('alt+2'); settle(d); eq(d.focused(), 'c'); return f'the hanging window went after {took:.1f} s'

@test()
def quit(d):
    """SIGTERM ends every window, then the window manager."""
    furnish(d); d.win('s', 'stubborn'); os.kill(d.windows['s'].p.pid, signal.SIGSTOP); t = time.time()
    eq(d.quit(), 0, 'exit code'); took = time.time() - t; time.sleep(.1); eq([n for n, w in d.windows.items() if not w.gone()], [], 'windows left'); assert took < 7
    eq(d.root.get_full_property(d.atom('_NET_ACTIVE_WINDOW'), X.AnyPropertyType), None); return f'{took:.1f} s'

@test()
def x_dies(d):
    """Without its X server it ends by itself."""
    d.win('a'); d.x.kill(); t = time.time(); eq(d.wm.wait(5), 0); return f'{time.time() - t:.2f} s'

@test()
def no_display(d):
    """Without a display, or with another window manager there, it says so and ends."""
    log = d.dir / 'other'; log.mkdir()
    for display, says in ((':399', 'cannot open the display'), (d.env['DISPLAY'], 'already running')):
        env = {**d.env, 'DISPLAY': display, 'DWM_RUNTIME_DIR': str(log), 'DWM_IPC_SOCKET': str(log / 'ipc.sock')}
        r = subprocess.run([d.wm_path], env=env, timeout=20, capture_output=True, text=True); eq(r.returncode, 1, display)
        text = (log / 'cbwm.log').read_text() + r.stderr; assert says in text, text

@test()
def quit_early(d):
    """SIGTERM while it starts."""
    d.quit(); s = d.start; d.wm = spawn([d.wm_path], env=d.env); time.sleep(.15); t = time.time(); assert d.quit(5) in (0, -signal.SIGTERM); return f'{time.time() - t:.2f} s'

# --- running them --------------------------------------------------------------------

def run(job):
    n, name = job; f, k = TESTS[name]; t = time.time()
    try:
        with Desk(n, **k) as d:
            try: note = f(d)
            except Exception:
                log = [l for l in d.log().splitlines() if not re.search('managing windows|listening|cbang: running', l)]
                raise AssertionError(traceback.format_exc(limit=-2) + '\n'.join(log[-12:]))
            log = [l for l in d.log().splitlines() if re.search(r'X error|OutOfBounds|Null|Error', l)]
        print(f'ok    {name:14}{time.time() - t:5.1f} s  {note or ""}' + ''.join('\n        ' + l for l in log[:4]), flush=True); return True
    except Exception as e: print(f'FAIL  {name:14}{time.time() - t:5.1f} s\n{e}', flush=True); return False

if __name__ == '__main__':
    args = sys.argv[1:]; jobs = 5
    if '-j' in args: i = args.index('-j'); jobs = int(args[i + 1]); del args[i:i + 2]
    slow = [a[1:] for a in args if a[0] == '-']; args = [a for a in args if a[0] != '-']      # -NAME: all but that one
    build(); wanted = args or [n for n in TESTS if n not in slow]
    apart = [n for n in wanted if TESTS[n][1].get('main')]
    with ThreadPoolExecutor(jobs) as pool: ok = list(pool.map(run, ((110 + i, n) for i, n in enumerate(wanted) if n not in apart)))
    ok += [run((150, n)) for n in apart]
    print(f'{sum(ok)} of {len(ok)} passed'); sys.exit(not all(ok))
