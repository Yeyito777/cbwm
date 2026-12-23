#include <X11/Xatom.h>
#include <X11/Xlib.h>
#include <X11/Xutil.h>
#include <errno.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>

static Window
create_window(Display *display, int screen, const char *title, Window transient, int fullscreen)
{
	Window window = XCreateSimpleWindow(
		display, RootWindow(display, screen), 30, 30, 500, 300, 1,
		BlackPixel(display, screen), WhitePixel(display, screen));
	XClassHint classhint = { .res_name = "dwm-ipc-test", .res_class = "DwmIpcTest" };
	Atom pidatom = XInternAtom(display, "_NET_WM_PID", False);
	unsigned long pid = (unsigned long)getpid();

	XStoreName(display, window, title);
	XSetClassHint(display, window, &classhint);
	XChangeProperty(display, window, pidatom, XA_CARDINAL, 32, PropModeReplace,
		(const unsigned char *)&pid, 1);
	if (transient) XSetTransientForHint(display, window, transient);
	if (fullscreen) {
		Atom state = XInternAtom(display, "_NET_WM_STATE", False);
		Atom full = XInternAtom(display, "_NET_WM_STATE_FULLSCREEN", False);
		XChangeProperty(display, window, state, XA_ATOM, 32, PropModeReplace,
			(const unsigned char *)&full, 1);
	}
	XSelectInput(display, window, StructureNotifyMask | ExposureMask);
	XMapWindow(display, window);
	XFlush(display);
	return window;
}

int
main(int argc, char **argv)
{
	Display *display;
	Window first, second = 0, transient = 0;
	const char *title = "dwm-ipc-test";
	int wantsecond = 0, wanttransient = 0, fullscreen = 0, seconds = 8, i;
	struct timespec delay = { .tv_sec = 0, .tv_nsec = 250000000L };

	for (i = 1; i < argc; i++) {
		if (!strcmp(argv[i], "--title") && i + 1 < argc) title = argv[++i];
		else if (!strcmp(argv[i], "--second")) wantsecond = 1;
		else if (!strcmp(argv[i], "--transient")) wanttransient = 1;
		else if (!strcmp(argv[i], "--fullscreen")) fullscreen = 1;
		else if (!strcmp(argv[i], "--seconds") && i + 1 < argc) seconds = atoi(argv[++i]);
		else {
			fprintf(stderr, "usage: %s [--title TEXT] [--second] [--transient] [--fullscreen] [--seconds N]\n", argv[0]);
			return 2;
		}
	}
	if (!(display = XOpenDisplay(NULL))) {
		fprintf(stderr, "cannot open DISPLAY: %s\n", strerror(errno));
		return 1;
	}
	first = create_window(display, DefaultScreen(display), title, 0, fullscreen);
	nanosleep(&delay, NULL);
	if (wantsecond) second = create_window(display, DefaultScreen(display), "dwm-ipc-test-second", 0, 0);
	if (wanttransient) transient = create_window(display, DefaultScreen(display), "dwm-ipc-test-dialog", first, 0);
	(void)second;
	(void)transient;
	sleep((unsigned int)seconds);
	XCloseDisplay(display);
	return 0;
}
