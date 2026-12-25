"""A desktop of its own for tests: Xephyr plus a window manager, with test windows."""
import json, os, pathlib, re, select, shutil, signal, socket, subprocess, sys, tempfile, time
from Xlib import X, XK, Xatom, display, error, protocol
from Xlib.ext import xtest
import numpy as np

HERE = pathlib.Path(__file__).resolve().parent
CBWM = str(HERE.parent / 'cbwm')
PROGRAM = HERE.parent / 'wm'
OUTER = dict(os.environ)       # where Xephyr shows itself
MODS = {'alt': 'Alt_L', 'shift': 'Shift_L', 'ctrl': 'Control_L', 'super': 'Super_L'}

# One cbang throughout, else every desktop compiles for itself: the one cbwm would use.
CBANG = os.environ.get('CBWM_CBANG') or next((c for c in ('/usr/local/lib/cbwm/cbang', shutil.which('cbang')) if c and os.path.exists(c)), 'cbang')
os.environ['PATH'] = os.path.dirname(CBANG) + ':' + os.environ['PATH']

STARTED = []
def spawn(*a, **k): p = subprocess.Popen(*a, **k); STARTED.append(p); return p
def stopped(*_):
    """A test run that is cut short leaves nothing running."""
    for p in STARTED: p.kill()
    os._exit(1)
signal.signal(signal.SIGTERM, stopped)

def build():
    subprocess.run(['make', '-s', '-C', str(HERE.parent)], check=True)
    for c in (HERE / 'win.c', HERE / 'ipc/client.c'):
        o = c.with_suffix('')
        if not o.exists() or o.stat().st_mtime < c.stat().st_mtime: subprocess.run(['cc', '-O1', '-o', str(o), str(c), '-lX11'], check=True)
    subprocess.run(['cbang', 'build', str(PROGRAM)], check=True, stdout=subprocess.DEVNULL)

class Win:
    def __init__(s, desk, name, *opts):
        s.desk, s.name = desk, name
        s.p = spawn([str(HERE / 'win'), f'name={name}', *opts], env=desk.env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, bufsize=1)
        s.id = int(s.p.stdout.readline())
    def say(s, line):
        s.p.stdin.write(line + '\n'); s.p.stdin.flush()
    def heard(s, wait=0.0):
        out = []
        while select.select([s.p.stdout], [], [], wait)[0]:
            line = s.p.stdout.readline()
            if not line: break
            out.append(line.strip())
        return out
    def gone(s): return s.p.poll() is not None

class Desk:
    """Desk(n) is display :n. Its files are in a temporary directory, removed by close()."""
    def __init__(s, n, wm=CBWM, screens=('1600x900',), xinerama=True, args=(), env=None, keep=None, xresources=None, main=False, prepare=None):
        s.n, s.wm_path, s.args = n, wm, list(args)
        s.dir = pathlib.Path(keep or tempfile.mkdtemp(prefix=f'cbwm-test-{n}-'))
        if wm.startswith('COPY:'):      # a binary the test can replace
            shutil.copy(wm[5:], s.dir / 'dwm'); s.wm_path = str(s.dir / 'dwm')
        s.runtime = s.dir / 'runtime'
        s.ipc = str(s.runtime / 'ipc.sock')
        if main:                        # as the main desktop, with a home directory and an X password of its own
            s.runtime, s.ipc = s.dir / 'home/.runtime/cbwm', str(s.dir / f'xdg/dwm-_{n}.sock')
            (s.dir / 'home').mkdir(); (s.dir / 'xdg').mkdir(mode=0o700)
            subprocess.run(['xauth', '-q', '-f', str(s.dir / 'auth'), 'add', f':{n}', '.', os.urandom(16).hex()], check=True, stderr=subprocess.DEVNULL)
            os.environ['XAUTHORITY'] = str(s.dir / 'auth')      # for this process's own connection: run such a test alone in its process
        else: s.runtime.mkdir(exist_ok=True)
        if prepare: prepare(s)
        s.windows = {}
        s.outer = OUTER
        parent = {**s.outer, 'DWM_AI_TOKEN': f'cbwm-test-{n}', 'DWM_AI_LABEL': f'cbwm test {n}'}
        one = [a for size in screens for a in ('-screen', size)]
        s.x = spawn(['Xephyr', '-br', *(['-auth', str(s.dir / 'auth')] if main else ['-ac']), '-noreset', *one, '+xinerama' if xinerama else '-xinerama', '-name', f'cbwm-test-{n}', '-title', f'cbwm test {n}', f':{n}'], env=parent, stderr=open(s.dir / 'xephyr.log', 'w'))
        s.until(lambda: os.path.exists(f'/tmp/.X11-unix/X{n}'), 10)
        s.env = {k: v for k, v in os.environ.items() if not k.startswith(('DWM_', 'CBWM_', 'WINDOWID'))}
        s.env.update(DISPLAY=f':{n}', DWM_RUNTIME_DIR=str(s.runtime), DWM_IPC_SOCKET=s.ipc, CBWM_PROGRAM=str(PROGRAM), CBWM_CBANG=CBANG, **(env or {}))
        if main:
            for k in ('DWM_RUNTIME_DIR', 'DWM_IPC_SOCKET'): del s.env[k]
            s.env.update(HOME=str(s.dir / 'home'), XDG_RUNTIME_DIR=str(s.dir / 'xdg'), XAUTHORITY=str(s.dir / 'auth'))
        for _ in range(100):
            try: s.d = display.Display(f':{n}'); break
            except Exception: time.sleep(.05)
        s.d.set_error_handler(lambda *a: None)
        s.root = s.d.screen().root
        s.width, s.height = s.d.screen().width_in_pixels, s.d.screen().height_in_pixels
        s.d.change_keyboard_control(auto_repeat_mode=X.AutoRepeatModeOff); s.d.sync()
        s.status('status')
        if xresources: s.root.change_property(Xatom.RESOURCE_MANAGER, Xatom.STRING, 8, xresources.encode()); s.d.sync()
        s.start()
    # --- the window manager -------------------------------------------------------
    def start(s, wait=20):
        try: os.unlink(s.ipc)
        except FileNotFoundError: pass
        s.wm = spawn([s.wm_path, *s.args], env=s.env, cwd=s.env['HOME'], stdout=open(s.dir / 'wm.out', 'a'), stderr=subprocess.STDOUT)
        s.until(s.listening, wait, 'the window manager listens')
    def listening(s, name=None):
        try: r = s.rq('hello'); return not name or r['name'] == name
        except (OSError, ValueError): return False
    def quit(s, wait=12):
        s.wm.send_signal(signal.SIGTERM); return s.wm.wait(wait)
    def log(s):
        return ''.join(f.read_text(errors='replace') for f in s.runtime.glob('*wm.log'))
    def close(s):
        for w in s.windows.values(): w.p.kill()
        if s.wm.poll() is None:
            s.wm.send_signal(signal.SIGTERM)
            try: s.wm.wait(8)
            except subprocess.TimeoutExpired: s.wm.kill()
        try: s.d.close()
        except (AttributeError, error.ConnectionClosedError): pass
        s.x.terminate(); s.x.wait(10)
        shutil.rmtree(s.dir, ignore_errors=True)
    def __enter__(s): return s
    def __exit__(s, *a): s.close()
    def until(s, f, wait=5.0, what=None):
        end = time.monotonic() + wait
        while True:
            r = f()
            if r: return r
            if time.monotonic() > end:
                if what: raise AssertionError(f':{s.n} waited {wait} s until {what}\n{s.log()[-1500:]}')
                return r
            time.sleep(.01)
    # --- its control socket -------------------------------------------------------
    def raw(s, line, wait=10):
        k = socket.socket(socket.AF_UNIX); k.settimeout(wait); k.connect(s.ipc)
        k.sendall(line if isinstance(line, bytes) else line.encode()); d = b''
        while not d.endswith(b'\n'):
            got = k.recv(65536)
            if not got: break
            d += got
        k.close(); return json.loads(d)
    def ask(s, m, **p): return s.raw(json.dumps({'id': 1, 'method': m, **p}) + '\n')
    def rq(s, m, **p):
        r = s.ask(m, **p)
        if not r['ok']: raise ValueError((m, p, r))
        return r['result']
    # --- windows ------------------------------------------------------------------
    def win(s, name, *opts, managed=True):
        w = s.windows[name] = Win(s, name, *opts)
        if managed: s.until(lambda: w.id in s.managed(), 5, f'{name} is managed')
        return w
    def managed(s): return [int(c['win'], 16) for c in s.rq('clients/list')['clients']]
    def names(s): return {w.id: n for n, w in s.windows.items()}
    def agent(s, name, token, *opts, **env):
        """A window of an AI agent: it gets a workspace of its own."""
        old = s.env; s.env = {**old, 'DWM_AI_TAG': '1', 'DWM_AI_TOKEN': token, 'DWM_AI_LABEL': f'agent {token}', 'DWM_AI_POLICY': 'autodelete-pristine', **env}
        try: return s.win(name, *opts)
        finally: s.env = old
    def drop(s, name):
        w = s.windows.pop(name); w.p.stdin.close(); w.p.wait(5)
        s.until(lambda: w.id not in s.managed(), 5, f'{name} is gone')
    def atom(s, name): return s.d.get_atom(name)
    def prop(s, win, name, kind=X.AnyPropertyType):
        try: r = (win if not isinstance(win, int) else s.d.create_resource_object('window', win)).get_full_property(s.atom(name), kind)
        except error.XError: return None
        return None if r is None else r.value
    def geometry(s, win):
        w = s.d.create_resource_object('window', win)
        try: g = w.get_geometry(); a = w.get_attributes()
        except error.XError: return None
        return g.x, g.y, g.width, g.height, g.border_width, a.map_state == X.IsViewable
    def focused(s):
        f = s.d.get_input_focus().focus
        return s.names().get(f.id, 'root' if f.id == s.root.id else hex(f.id)) if hasattr(f, 'id') else f
    def status(s, text): s.root.change_property(Xatom.WM_NAME, Xatom.STRING, 8, text.encode()); s.d.sync()   # as dwmblocks does
    # --- input --------------------------------------------------------------------
    def code(s, name):
        return s.d.keysym_to_keycode(XK.string_to_keysym(name))
    def key(s, combo, up=True):
        *mods, last = combo.split('+')
        codes = [s.code(MODS[m]) for m in mods]
        for c in codes: xtest.fake_input(s.d, X.KeyPress, c)
        xtest.fake_input(s.d, X.KeyPress, s.code(last)); xtest.fake_input(s.d, X.KeyRelease, s.code(last))
        for c in reversed(codes): xtest.fake_input(s.d, X.KeyRelease, c)
        s.d.sync()
    def move(s, x, y): xtest.fake_input(s.d, X.MotionNotify, x=int(x), y=int(y)); s.d.sync()
    def hold(s, *mods):
        for m in mods: xtest.fake_input(s.d, X.KeyPress, s.code(MODS[m]))
        s.d.sync()
    def release(s, *mods):
        for m in mods: xtest.fake_input(s.d, X.KeyRelease, s.code(MODS[m]))
        s.d.sync()
    def press(s, b): xtest.fake_input(s.d, X.ButtonPress, b); s.d.sync()
    def lift(s, b): xtest.fake_input(s.d, X.ButtonRelease, b); s.d.sync()
    def click(s, x, y, b=1, *mods):
        s.move(x, y); time.sleep(.08); s.hold(*mods); s.press(b); s.lift(b); s.release(*mods)
    # --- what it looks like -------------------------------------------------------
    def shot(s):
        i = s.root.get_image(0, 0, s.width, s.height, X.ZPixmap, 0xffffffff)
        return np.frombuffer(i.data, np.uint32).reshape(s.height, s.width) & 0xffffff
    def state(s):
        """All that can be seen from outside, with names instead of window numbers."""
        names = s.names()
        def nm(v): return None if v in (None, '0x0') else names.get(int(v, 16) if isinstance(v, str) else v, '?')
        cs = [{**{k: v for k, v in c.items() if k not in ('win', 'pid')}, 'win': nm(c['win'])} for c in s.rq('clients/list')['clients']]
        ts = [{k: v for k, v in t.items() if k != 'id'} for t in s.rq('tags/list')['tags']]
        ms = [{**m, 'selectedClient': nm(m['selectedClient'])} for m in s.rq('monitors/list')['monitors']]
        order = [names[w.id] for w in s.root.query_tree().children if w.id in names]
        def visible(w):
            g = s.geometry(w); return None if not g else (g[0] if -g[2] < g[0] < s.width else 'off', *g[1:])
        active = s.prop(s.root, '_NET_ACTIVE_WINDOW'); listed = s.prop(s.root, '_NET_CLIENT_LIST')
        return {'clients': cs, 'tags': ts, 'monitors': ms,
                'geometry': {n: visible(w.id) for n, w in s.windows.items()},
                'stacking': [n for n in order if (visible(s.windows[n].id) or ('off',))[0] != 'off'],
                'wm_state': {n: (lambda p: None if p is None else p[0])(s.prop(w.id, 'WM_STATE')) for n, w in s.windows.items()},
                'net_state': {n: [s.d.get_atom_name(a) for a in s.prop(w.id, '_NET_WM_STATE') or []] for n, w in s.windows.items()},
                'active': None if not active else nm(active[0]), 'listed': [nm(v) for v in listed or []], 'focus': s.focused()}
    def saved(s):
        """The session files."""
        o = {}
        for f in sorted(s.runtime.rglob('*')):
            rel = str(f.relative_to(s.runtime))
            if rel.split('/')[0] in ('program', 'good') or rel.endswith(('.log', '.log.1', '.sock', '.tmp', 'pid')): continue
            rel = re.sub(r'(?:@\d+)?-\d+\.save', '-PID.save', rel)
            while rel in o: rel += '+'
            o[rel] = f.read_text(errors='replace').splitlines() if f.is_file() else 'dir'
        return o

def difference(a, b, at=''):
    """Where two states differ, as lines."""
    if isinstance(a, tuple) and isinstance(b, tuple): a, b = list(a), list(b)
    if type(a) != type(b): return [f'{at}: {a!r} | {b!r}']
    if isinstance(a, dict):
        return [l for k in {**a, **b} for l in (difference(a[k], b[k], f'{at}/{k}') if k in a and k in b else [f'{at}/{k}: {a.get(k, "-")!r} | {b.get(k, "-")!r}'])]
    if isinstance(a, list) and len(a) == len(b): return [l for i, (p, q) in enumerate(zip(a, b)) for l in difference(p, q, f'{at}/{i}')]
    return [] if a == b else [f'{at}: {a!r} | {b!r}']
