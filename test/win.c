/* A window for the tests: made as the arguments say, changed by lines on stdin.
 *
 * win [name=N] [sibling=N] [title=T] [class=C] [size=WxH] [at=X,Y] [min=WxH] [max=WxH] [inc=WxH]
 *     [base=WxH] [aspect=A/B-C/D] [transient=ID] [colour=RRGGBB] [dialog] [stubborn] [noinput]
 *     [stay]: live on without a stdin [takefocus] [activate] [fullscreen] [urgent] [override] [iconic] [widget] [nopid] [border=N]
 *     [startedby=PID]: of a cbang program that had waited to be used
 * It prints its window's number, then a line per thing that happens to it. */
#include <X11/Xatom.h>
#include <X11/Xlib.h>
#include <X11/Xutil.h>
#include <poll.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

static Display *d;
static Window w, root;
static Atom wmdelete, protocols, takefocus, state, full;

static const char *
opt(int n, char **v, const char *name)
{
	size_t l = strlen(name);
	for (int i = 1; i < n; i++)
		if (!strncmp(v[i], name, l) && (v[i][l] == '=' || !v[i][l]))
			return v[i][l] ? v[i] + l + 1 : v[i];
	return NULL;
}

static int
ignore(Display *disp, XErrorEvent *e)
{
	(void)disp, (void)e;
	return 0;
}

static void
message(Atom type, long a, long b, long c, long e)
{
	XEvent ev = { .xclient = { .type = ClientMessage, .window = w, .message_type = type, .format = 32, .data.l = { a, b, c, e } } };
	XSendEvent(d, root, False, SubstructureRedirectMask | SubstructureNotifyMask, &ev);
}

static void
urgent(int on)
{
	XWMHints h = { .flags = InputHint | (on ? XUrgencyHint : 0), .input = True };
	XSetWMHints(d, w, &h);
}

int
main(int n, char **v)
{
	XSizeHints h = { 0 };
	XClassHint ch;
	XSetWindowAttributes a = { 0 };
	const char *s, *name = (s = opt(n, v, "name")) ? s : "win", *title = (s = opt(n, v, "title")) ? s : name;
	int x = 0, y = 0, b = 0, ww = 200, hh = 150, stubborn = opt(n, v, "stubborn") != NULL, stay = opt(n, v, "stay") != NULL, in = 0;
	char line[1024], *arg;
	size_t fill = 0;

	if (!(d = XOpenDisplay(NULL)))
		return 1;
	XSetErrorHandler(ignore);
	root = DefaultRootWindow(d);
	wmdelete = XInternAtom(d, "WM_DELETE_WINDOW", False);
	protocols = XInternAtom(d, "WM_PROTOCOLS", False);
	takefocus = XInternAtom(d, "WM_TAKE_FOCUS", False);
	state = XInternAtom(d, "_NET_WM_STATE", False);
	full = XInternAtom(d, "_NET_WM_STATE_FULLSCREEN", False);
	if ((s = opt(n, v, "size")))
		sscanf(s, "%dx%d", &ww, &hh);
	if ((s = opt(n, v, "at")) && sscanf(s, "%d,%d", &x, &y) == 2)
		h.flags |= USPosition;
	if ((s = opt(n, v, "border")))
		b = atoi(s);
	if ((s = opt(n, v, "min")) && sscanf(s, "%dx%d", &h.min_width, &h.min_height) == 2)
		h.flags |= PMinSize;
	if ((s = opt(n, v, "max")) && sscanf(s, "%dx%d", &h.max_width, &h.max_height) == 2)
		h.flags |= PMaxSize;
	if ((s = opt(n, v, "inc")) && sscanf(s, "%dx%d", &h.width_inc, &h.height_inc) == 2)
		h.flags |= PResizeInc;
	if ((s = opt(n, v, "base")) && sscanf(s, "%dx%d", &h.base_width, &h.base_height) == 2)
		h.flags |= PBaseSize;
	if ((s = opt(n, v, "aspect")) && sscanf(s, "%d/%d-%d/%d", &h.min_aspect.x, &h.min_aspect.y, &h.max_aspect.x, &h.max_aspect.y) == 4)
		h.flags |= PAspect;
	a.background_pixel = (s = opt(n, v, "colour")) ? strtoul(s, NULL, 16) : 0x203040;
	a.override_redirect = opt(n, v, "override") != NULL;
	a.event_mask = StructureNotifyMask | KeyPressMask | FocusChangeMask | ButtonPressMask;
	w = XCreateWindow(d, root, x, y, ww, hh, b, CopyFromParent, InputOutput, CopyFromParent, CWBackPixel | CWOverrideRedirect | CWEventMask, &a);
	ch.res_name = (char *)name;
	ch.res_class = (char *)((s = opt(n, v, "class")) ? s : opt(n, v, "widget") ? "RecordCallWidget" : "Win");
	XSetClassHint(d, w, &ch);
	XStoreName(d, w, title);
	XSetWMNormalHints(d, w, &h);
	if (opt(n, v, "noinput")) {
		XWMHints wh = { .flags = InputHint, .input = False };
		XSetWMHints(d, w, &wh);
	} else if (opt(n, v, "iconic")) {
		XWMHints wh = { .flags = StateHint, .initial_state = IconicState };
		XSetWMHints(d, w, &wh);
	} else
		urgent(opt(n, v, "urgent") != NULL);
	{
		Atom p[2];
		int k = 0;
		if (!opt(n, v, "nodelete"))
			p[k++] = wmdelete;
		if (opt(n, v, "takefocus"))
			p[k++] = takefocus;
		if (k)
			XSetWMProtocols(d, w, p, k);
	}
	if (opt(n, v, "dialog")) {
		Atom t = XInternAtom(d, "_NET_WM_WINDOW_TYPE_DIALOG", False);
		XChangeProperty(d, w, XInternAtom(d, "_NET_WM_WINDOW_TYPE", False), XA_ATOM, 32, PropModeReplace, (unsigned char *)&t, 1);
	}
	if (opt(n, v, "fullscreen"))
		XChangeProperty(d, w, state, XA_ATOM, 32, PropModeReplace, (unsigned char *)&full, 1);
	if ((s = opt(n, v, "transient")))
		XSetTransientForHint(d, w, strtoul(s, NULL, 0));
	if ((s = opt(n, v, "startedby"))) {
		long pid = atol(s);
		XChangeProperty(d, w, XInternAtom(d, "_CBANG_STARTED_BY", False), XA_CARDINAL, 32, PropModeReplace, (unsigned char *)&pid, 1);
	}
	Atom active = XInternAtom(d, "_NET_ACTIVE_WINDOW", False);
	XMapWindow(d, w);
	if ((s = opt(n, v, "sibling"))) {
		Window other = XCreateSimpleWindow(d, root, x, y, ww, hh, b, 0, a.background_pixel);
		XStoreName(d, other, s);
		XMapWindow(d, other);
	}
	if (opt(n, v, "activate"))
		message(active, 1, 0, 0, 0);
	XFlush(d);
	printf("%lu\n", w);
	fflush(stdout);
	for (;;) {
		struct pollfd p[2] = { { .fd = ConnectionNumber(d), .events = POLLIN }, { .fd = in, .events = POLLIN } };
		while (XPending(d)) {
			XEvent e;
			XNextEvent(d, &e);
			if (e.type == ClientMessage && e.xclient.message_type == protocols) {
				if ((Atom)e.xclient.data.l[0] == wmdelete) {
					puts("delete");
					if (!stubborn)
						return 0;
				} else if ((Atom)e.xclient.data.l[0] == takefocus)
					puts("takefocus");
			} else if (e.type == ConfigureNotify && e.xconfigure.send_event)
				printf("configure %d %d %d %d %d\n", e.xconfigure.x, e.xconfigure.y, e.xconfigure.width, e.xconfigure.height, e.xconfigure.border_width);
			else if (e.type == KeyPress)
				printf("key %u %u\n", e.xkey.keycode, e.xkey.state);
			else if (e.type == ButtonPress)
				printf("button %u %d %d\n", e.xbutton.button, e.xbutton.x, e.xbutton.y);
			fflush(stdout);
		}
		if (poll(p, 2, -1) < 0)
			continue;
		if (!p[1].revents)
			continue;
		{
			ssize_t got = read(0, line + fill, sizeof line - 1 - fill);
			char *nl;
			int q[4] = { 0 };
			if (got <= 0 && !stay)
				return 0;
			if (got <= 0) {
				in = -1;
				continue;
			}
			line[fill += (size_t)got] = '\0';
			while ((nl = strchr(line, '\n'))) {
				*nl = '\0';
				arg = strchr(line, ' ');
				arg = arg ? arg + 1 : line + strlen(line);
				sscanf(arg, "%d %d %d %d", q, q + 1, q + 2, q + 3);
				if (!strncmp(line, "title", 5)) XStoreName(d, w, arg);
				else if (!strncmp(line, "utf8", 4)) XChangeProperty(d, w, XInternAtom(d, "_NET_WM_NAME", False), XInternAtom(d, "UTF8_STRING", False), 8, PropModeReplace, (unsigned char *)arg, (int)strlen(arg));
				else if (!strncmp(line, "latin", 5)) XChangeProperty(d, w, XA_WM_NAME, XA_STRING, 8, PropModeReplace, (unsigned char *)arg, (int)strlen(arg));
				else if (!strncmp(line, "urgent", 6)) urgent(q[0]);
				else if (!strncmp(line, "full", 4)) message(state, q[0], (long)full, 0, 1);
				else if (!strncmp(line, "activate", 8)) message(active, 1, 0, 0, 0);
				else if (!strncmp(line, "configure", 9)) XMoveResizeWindow(d, w, q[0], q[1], (unsigned)q[2], (unsigned)q[3]);
				else if (!strncmp(line, "size", 4)) XResizeWindow(d, w, (unsigned)q[0], (unsigned)q[1]);
				else if (!strncmp(line, "border", 6)) XSetWindowBorderWidth(d, w, (unsigned)q[0]);
				else if (!strncmp(line, "raise", 5)) XRaiseWindow(d, w);
				else if (!strncmp(line, "unmap", 5)) XUnmapWindow(d, w);
				else if (!strncmp(line, "withdraw", 8)) XWithdrawWindow(d, w, DefaultScreen(d));
				else if (!strncmp(line, "map", 3)) XMapWindow(d, w);
				else if (!strncmp(line, "transient", 9)) XSetTransientForHint(d, w, (Window)strtoul(arg, NULL, 0));
				else if (!strncmp(line, "hints", 5)) {
					XSizeHints g = { .flags = PMinSize | PMaxSize, .min_width = q[0], .min_height = q[1], .max_width = q[2], .max_height = q[3] };
					XSetWMNormalHints(d, w, &g);
				} else if (!strncmp(line, "save", 4)) XChangeProperty(d, w, XInternAtom(d, "_DWM_SAVE_ARGV", False), XA_STRING, 8, PropModeReplace, (unsigned char *)arg, (int)strlen(arg));
				else if (!strncmp(line, "die", 3)) _exit(0);
				memmove(line, nl + 1, strlen(nl + 1) + 1);
				fill = strlen(line);
			}
			XFlush(d);
		}
	}
}
