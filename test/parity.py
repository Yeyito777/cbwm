#!/usr/bin/env python3
"""Do the same things to two window managers and compare all that can be seen.

The screens are 75 dpi, because dwm draws characters its font lacks as if they were.
The status leaves room for a title: dwm shows what was there before if it does not.
Left out, because cbwm does better on purpose: locking (test_wm.py), windows on every
workspace, showing a window without focus.

parity.py OLD [NEW] [--seed N] [--steps N] [--screens 1600x900,1280x1024] [--at DISPLAY] [--stop]
"""
import argparse, random, sys, time
from concurrent.futures import ThreadPoolExecutor
from desk import *
from PIL import Image

p = argparse.ArgumentParser()
p.add_argument('old'); p.add_argument('new', nargs='?', default=CBWM)
p.add_argument('--seed', type=int, default=1); p.add_argument('--steps', type=int, default=150)
p.add_argument('--screens', default='960x600'); p.add_argument('--at', type=int, default=60); p.add_argument('--stop', action='store_true')
p.add_argument('--persist', action='store_true'); p.add_argument('-v', action='store_true'); p.add_argument('--seconds', type=float, default=45)
o = p.parse_args(); R = random.Random(o.seed); build()
W, H = map(int, o.screens.split(',')[0].split('x'))
pool = ThreadPoolExecutor(2)
A, B = pool.map(lambda x: Desk(x[0], x[1], o.screens.split(','), ['--persist'] if o.persist else [], xresources='Xft.dpi: 75\n'), ((o.at, o.old), (o.at + 1, o.new)))
both = lambda f: list(pool.map(f, (A, B)))
n = 0; bad = 0

COLOURS = ['203040', '402030', '304020', '205050', '504020', '302050']
def new(R):
    global n; n += 1; name = f'w{n}'; opts = [f'colour={R.choice(COLOURS)}']
    k = R.random()
    if k < .1: opts += ['dialog', f'size={R.randint(50, 900)}x{R.randint(50, 700)}', f'at={R.randint(0, W)},{R.randint(0, H)}']
    elif k < .16: opts += ['min=300x200', 'max=300x200', 'size=300x200']
    elif k < .24: opts += ['inc=7x15', 'base=4x4', 'min=11x19']
    elif k < .28: opts += ['aspect=4/3-16/9', 'dialog', 'size=640x360']
    elif k < .32: opts += ['fullscreen']
    elif k < .36: opts += ['class=Gimp', 'size=500x400', f'at={R.randint(0, max(0, W - 500))},{R.randint(0, max(0, H - 400))}']
    elif k < .39: opts += ['urgent']
    elif k < .42: opts += ['noinput', 'takefocus']
    elif k < .5 and A.windows: opts += ['TRANSIENT', R.choice(list(A.windows)), 'size=240x160']
    if R.random() < .3: opts += [f'border={R.randint(0, 4)}']
    def f(x):
        q = list(opts)
        if 'TRANSIENT' in q: i = q.index('TRANSIENT'); q[i:i + 2] = [f'transient={x.windows[q[i + 1]].id}']
        x.win(name, *q)
    return f'open {name} {" ".join(opts[1:])}', f
def pick(R): return R.choice(list(A.windows)) if A.windows else None
def tell(line):
    def g(R):
        w = pick(R)
        if not w: return new(R)
        text = line(R) if callable(line) else line
        return f'{w}: {text}', lambda x: x.windows[w].say(text)
    return g
def close(R):
    w = pick(R)
    return (f'close {w}', lambda x: x.drop(w)) if w else new(R)
def key(*combos):
    def g(R): c = R.choice(combos); return f'key {c}', lambda x: x.key(c)
    return g
def pointer(R):
    x, y = R.randint(0, A.width - 1), R.randint(0, A.height - 1); return f'move {x},{y}', lambda d: d.move(x, y)
def click(R):
    x, y, b = R.randint(0, A.width - 1), R.randint(20, A.height - 1), R.choice((1, 3)); return f'click {b} at {x},{y}', lambda d: d.click(x, y, b)
def barclick(R):
    x, b, m = R.choice((R.randint(0, 200), R.randint(0, W - 1))), R.choice((1, 3)), R.choice(((), ('alt',))); return f'bar click {m}{b} at {x}', lambda d: d.click(x, 5, b, *m)
def drag(R):
    x, y, b = R.randint(0, W - 1), R.randint(20, H - 1), R.choice((1, 1, 3)); u, v = R.randint(0, A.width - 1), R.randint(0, H - 1)
    def f(d):
        d.move(x, y); d.hold('alt'); d.press(b); time.sleep(.06)
        for i in range(1, 6): d.move(x + (u - x) * i // 5, y + (v - y) * i // 5); time.sleep(.02)
        d.lift(b); d.release('alt')
    return f'drag {b} from {x},{y} to {u},{v}', f
def floating(R):
    x, y = R.randint(0, W - 1), R.randint(20, H - 1); return f'float at {x},{y}', lambda d: d.click(x, y, 2, 'alt')
def status(R):
    t = R.choice(('status', 'cpu 12% | 14:22', 'ünïcode ✓ → 日本 | 5', 'x' * R.randint(1, 50))); return f'status {t[:20]!r}', lambda d: d.status(t)
def ipc(m, args):
    def g(R):
        a = args(R)
        if a is None: return pointer(R)
        def f(d):
            q = {k: hex(d.windows[v].id) if k == 'window' else v for k, v in a.items()}; d.said = {k: v for k, v in d.ask(m, **q).items() if k != 'result'}
        return f'ipc {m} {a}', f
    return g
tags = lambda R, m=0: R.randint(0, max(0, sum(t['monitor'] == m for t in A.rq('tags/list')['tags']) - 1))
mon = lambda R: R.randrange(len(o.screens.split(',')))
def onwin(**k): return lambda R: (lambda w: w and {'window': w, **{a: (v(R) if callable(v) else v) for a, v in k.items()}})(pick(R))
def full(x): return sum(t['monitor'] == 0 for t in x['tags'])
digits = [str(i) for i in range(1, 10)]
STEPS = [(9, new), (4, close), (8, key('alt+j', 'alt+k')), (4, key('alt+Return')), (4, key('alt+h', 'alt+l')), (2, key('alt+i', 'alt+m')), (1, key('alt+b')),
         (6, key('alt+shift+j', 'alt+shift+k')), (4, key('alt+e', 'alt+shift+e')), (6, key('alt+o', 'alt+shift+o')), (3, key('alt+Tab')),
         (1, key('alt+0', 'alt+shift+0')), (6, key(*['alt+' + d for d in digits[:5]])), (2, key(*['alt+ctrl+' + d for d in digits[:5]])),
         (4, key(*['alt+shift+' + d for d in digits[:5]])), (2, key(*['alt+ctrl+shift+' + d for d in digits[:5]])), (2, key('alt+shift+c')), (1, key('alt+shift+x')),
         (7, pointer), (4, click), (4, barclick), (4, drag), (3, floating), (2, status),
         (2, tell(lambda R: 'title ' + R.choice(('one', 'a much longer title ' * 6, '', 'tab\tbed')))), (1, tell(lambda R: 'utf8 ' + R.choice(('ünï ✓', '日本語', 'é')))),
         (2, tell(lambda R: f'urgent {R.randint(0, 1)}')), (3, tell(lambda R: f'full {R.randint(0, 2)}')), (2, tell('activate')), (1, tell('raise')), (1, tell('unmap')), (1, tell('map')),
         (2, tell(lambda R: f'configure {R.randint(-50, W)} {R.randint(-50, H)} {R.randint(20, 900)} {R.randint(20, 700)}')), (1, tell(lambda R: f'size {R.randint(20, 900)} {R.randint(20, 700)}')),
         (1, tell('hints 250 250 250 250')), (1, tell('hints 10 10 0 0')),
         (2, ipc('tag/view', lambda R: {'monitor': mon(R), 'index': tags(R), 'mode': R.choice(('replace', 'toggle', 'add'))})),
         (2, ipc('tag/create', lambda R: {'monitor': mon(R), 'index': R.randint(0, tags(R) + 1), 'select': R.random() < .5})),
         (2, ipc('client/tag', onwin(index=lambda R: tags(R), mode=lambda R: R.choice(('replace', 'toggle')), follow=lambda R: R.random() < .5))),
         (1, ipc('client/show', onwin())), (1, ipc('client/focus', onwin()))]
if o.persist: STEPS += [(4, tell(lambda R: f'save st -e run {R.randint(1, 9)}'))]
if ',' in o.screens: STEPS += [(4, key('alt+comma', 'alt+period')), (4, key('alt+shift+comma', 'alt+shift+period'))]
weights, makers = zip(*STEPS)

def files(d):
    # dwm saves a tiled window's place before it is laid out again, and nothing reads it
    return {k: [l for l in v if 'isfloating=1' in v or l[:2] not in ('x=', 'y=', 'w=', 'h=')] if type(v) is list else v for k, v in d.saved().items() if v != 'dir'}
def look(d): return d.state(), files(d) if o.persist else {}, getattr(d, 'said', None)
def compare():
    lines = []
    for wait in (.02, .03, .05, .1, .2, .3, .5, .5):
        time.sleep(wait); (sa, fa, ra), (sb, fb, rb) = both(look)
        lines = difference(sa, sb) + difference(fa, fb, 'saved') + difference(ra, rb, 'answer')
        if lines and wait < .5: continue
        ia, ib = both(Desk.shot)
        px = int((ia != ib).sum())
        if px: ys, xs = np.nonzero(ia != ib); lines.append(f'{px} pixels in {xs.min()},{ys.min()} to {xs.max()},{ys.max()}')
        if not lines: return []
    for d, i in ((A, ia), (B, ib)): Image.fromarray(np.dstack([(i >> 16) & 255, (i >> 8) & 255, i & 255]).astype('uint8')).save(f'/tmp/parity-{o.seed}{"ab"[d is B]}.png')
    return lines
try:
    began = time.time(); first = compare()
    if first: print('at the start:', *first, sep='\n   ')
    before = []; history = []; seen = {}
    for step in range(o.steps):
        if time.time() - began > o.seconds: break
        name, f = R.choices(makers, weights)[0](R)
        if 'shift+x' in name or 'shift+c' in name:       # which window goes is decided by the focus
            f0 = f
            def f(d, f0=f0): f0(d); time.sleep(.15); d.windows = {k: w for k, w in d.windows.items() if not w.gone()}
        try: both(f)
        except Exception as e: print(f'{step} {name}: {type(e).__name__} {str(e)[:600]}'); bad += 1; break
        for d in (A, B): d.windows = {k: w for k, w in d.windows.items() if not w.gone()}
        lines = compare() if set(A.windows) == set(B.windows) else [f'windows {set(A.windows) ^ set(B.windows)}']
        if lines and lines != before:
            bad += 1; print(*[f'   ({l})' for l in history[-(14 if o.stop else 1):]], sep='\n'); print(f'{step} {name}', *[l[:300] for l in lines[:12]], sep='\n   ', flush=True)
            if o.stop and seen:
                now = A.state()
                for k, v in (('before', seen), ('after', now)): print(f"  {k}:", *[f"{m['selectedTags']} {m['selectedClient']}{'*' if m['focused'] else ''} |" for m in v['monitors']], f"stacking {v['stacking']} clients", *[f"{c['win']}:{c['monitor']}/{c['tags']}{'F' if c['floating'] else ''}{'S' if c['fullscreen'] else ''}" for c in v['clients']])
            if o.stop or bad >= 12: break
        before = lines; history.append(name)
        seen = A.state() if o.stop else {}
    print(f'seed {o.seed}: {step + 1} steps, {bad} differences, {time.time() - began:.0f} s')
    e = [l for l in B.log().splitlines() if not re.search(r'managing windows|listening|cbang: running', l)]
    if e: print('its log:', *e[:15], sep='\n   ')
finally: both(Desk.close)
sys.exit(bad > 0)
