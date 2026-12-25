/* The process that stays: it keeps the C! program running and answers it. */
#define _GNU_SOURCE
#include <ctype.h>
#include <errno.h>
#include <fcntl.h>
#include <poll.h>
#include <signal.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <dirent.h>
#include <sys/prctl.h>
#include <sys/resource.h>
#include <sys/random.h>
#include <sys/signalfd.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/un.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

#include "starter.h"

#ifndef PREFIX
#define PREFIX "/usr/local"
#endif
#define FRAMEMAX (8U * 1024U * 1024U)

typedef struct {
	char *data;
	size_t len, cap;
} Buf;

char runtime[PATHMAX];         /* sessions, the log, the last good program */
char program[PATHMAX];         /* the C! program's directory */
static int nested;             /* a desktop inside another: it has a runtime directory of its own */
static char sockpath[108];
static char socketdir[PATHMAX];
static char ipcpath[108];
static int persist, handedover;
static int listener = -1, client = -1;
static Buf in, out;
static Buf state;              /* the C! side's latest description of itself */
static pid_t holder;
static int finished;           /* the C! side asked to end everything */
static int reexec;             /* start the starter again once it has ended */
static int ending;             /* the program was asked to end everything */
static int greeted;            /* this holder's program reached us */
static uint64_t holderstart;
static int badstarts;
static int managing;  /* the program manages the windows */
static int everran;   /* one did, since this process began */
static char exepath[PATHMAX];
static char **args;

static uint64_t
now(void)
{
	struct timespec ts;

	clock_gettime(CLOCK_MONOTONIC, &ts);
	return (uint64_t)ts.tv_sec * 1000U + (uint64_t)ts.tv_nsec / 1000000U;
}

void
die(const char *fmt, ...)
{
	va_list ap;

	fputs("cbwm: ", stderr);
	va_start(ap, fmt);
	vfprintf(stderr, fmt, ap);
	va_end(ap);
	fputc('\n', stderr);
	exit(1);
}

void
note(const char *fmt, ...)
{
	char line[1024] = "cbwm: ";
	va_list ap;
	size_t n;

	va_start(ap, fmt);
	vsnprintf(line + 6, sizeof line - 8, fmt, ap);
	va_end(ap);
	n = strlen(line);
	line[n++] = '\n';
	filelog(line, n);
}

int
withpath(char *buf, size_t size, const char *fmt, ...)
{
	va_list ap;
	int n;

	va_start(ap, fmt);
	n = vsnprintf(buf, size, fmt, ap);
	va_end(ap);
	return n >= 0 && (size_t)n < size;
}

static void
room(Buf *b, size_t more)
{
	if (b->len + more <= b->cap)
		return;
	b->cap = (b->len + more) * 2;
	if (!(b->data = realloc(b->data, b->cap)))
		die("out of memory");
}

static void
put(Buf *b, const void *data, size_t n)
{
	room(b, n);
	if (n)
		memcpy(b->data + b->len, data, n);
	b->len += n;
}

static void put32(Buf *b, uint32_t v) { put(b, &v, 4); }
static void puttext(Buf *b, const char *s) { put(b, s ? s : "", (s ? strlen(s) : 0) + 1); }

static size_t
begin(char op)
{
	size_t at = out.len;

	put32(&out, 0);
	put(&out, &op, 1);
	return at;
}

static void
end(size_t at)
{
	uint32_t n = (uint32_t)(out.len - at - 4);

	memcpy(out.data + at, &n, 4);
}

/* --- where things are --- */

static const char *
home(void)
{
	const char *h = getenv("HOME");

	return h && *h ? h : "/tmp";
}

static void
displayname(char *clean, size_t size)
{
	const char *d = getenv("DISPLAY");
	size_t i;

	if (!d || !*d)
		d = "unknown";
	for (i = 0; d[i] && i + 1 < size; i++)
		clean[i] = isalnum((unsigned char)d[i]) || strchr("_-.", d[i]) ? d[i] : '_';
	clean[i] = '\0';
}

int
isprogram(const char *dir)
{
	char path[PATHMAX];

	return withpath(path, sizeof path, "%s/changeable/main.cbang", dir) && access(path, R_OK) == 0;
}

/* The directory somebody edits. */
void
findsource(char *source, size_t size)
{
	const char *over = getenv("CBWM_PROGRAM");
	char to[PATHMAX];

	if (over && *over)
		withpath(source, size, "%s", over);
	else
		withpath(source, size, "%s/.config/cbwm", home());
	if (isprogram(source))
		return;
	if (!isprogram(PREFIX "/share/cbwm"))
		die("no program in %s or " PREFIX "/share/cbwm", source);
	makedirs(source);
	withpath(to, sizeof to, "%s/changeable", source);
	if (!copytree(PREFIX "/share/cbwm/changeable", to))
		die("cannot copy " PREFIX "/share/cbwm to %s", source);
}

/* What runs is a copy of what somebody edits, so that a half-finished edit is
 * in nobody's way: `cbwm apply` brings changes in. A nested desktop begins
 * with what the main one runs, unless it was given a program. */
static void
findprogram(void)
{
	const char *over = getenv("CBWM_PROGRAM");
	char source[PATHMAX], from[PATHMAX], to[PATHMAX];

	if (isprogram(program) && (handedover || !nested))
		return;
	withpath(source, sizeof source, "%s/.runtime/cbwm/program", home());
	if (!nested || (over && *over) || !isprogram(source))
		findsource(source, sizeof source);
	withpath(from, sizeof from, "%s/changeable", source);
	withpath(to, sizeof to, "%s/changeable", program);
	removetree(to);
	if (!copytree(from, to))
		die("cannot copy %s to %s", from, to);
	/* and what was built from it, so that it starts without compiling */
	withpath(from, sizeof from, "%s/binary", source);
	withpath(to, sizeof to, "%s/binary", program);
	removetree(to);
	copytree(from, to);
}

/* The one installed with this program, so that a new cbang elsewhere changes
 * nothing here until the next `make install`. */
const char *
cbang(void)
{
	static char path[PATHMAX];
	const char *over = getenv("CBWM_CBANG"), *dirs = getenv("PATH"), *p, *q;

	if (over && *over)
		return over;
	if (access(PREFIX "/lib/cbwm/cbang", X_OK) == 0)
		return PREFIX "/lib/cbwm/cbang";
	for (p = dirs ? dirs : ""; *p; p = *q ? q + 1 : q) {
		q = strchrnul(p, ':');
		if (withpath(path, sizeof path, "%.*s/cbang", (int)(q - p), p) && access(path, X_OK) == 0)
			return path;
	}
	withpath(path, sizeof path, "%s/.local/bin/cbang", home());
	return path;
}

static void
goodpath(char *path, size_t size)
{
	withpath(path, size, "%s/good", runtime);
}

/* The X server's password for local programs, from ~/.Xauthority. */
static size_t
cookie(unsigned char *dst, size_t size)
{
	const char *over = getenv("XAUTHORITY"), *display = getenv("DISPLAY"), *num;
	char path[PATHMAX], *data;
	unsigned char *p, *stop;
	size_t len, best = 0;

	if (over && *over)
		withpath(path, sizeof path, "%s", over);
	else
		withpath(path, sizeof path, "%s/.Xauthority", home());
	if (!display || !(num = strrchr(display, ':')) || !(data = readwhole(path, 1U << 20, &len)))
		return 0;
	num++;
	p = (unsigned char *)data;
	stop = p + len;
	while (p + 2 <= stop) {
		unsigned int family = p[0] << 8 | p[1], n[4], i;
		unsigned char *f[4];

		p += 2;
		for (i = 0; i < 4; i++) { /* address, display, name, data */
			if (p + 2 > stop)
				goto done;
			n[i] = p[0] << 8 | p[1];
			p += 2;
			if (n[i] > (size_t)(stop - p))
				goto done;
			f[i] = p;
			p += n[i];
		}
		if ((family == 256 || family == 65535) && !best
		&& (!n[1] || (strncmp((char *)f[1], num, n[1]) == 0 && !isdigit((unsigned char)num[n[1]])))
		&& n[2] == 18 && !memcmp(f[2], "MIT-MAGIC-COOKIE-1", 18) && n[3] <= size) {
			memcpy(dst, f[3], n[3]);
			best = n[3];
		}
	}
done:
	memset(data, 0, len);
	free(data);
	return best;
}

/* --- answers to the C! program --- */

static void
hello(void)
{
	unsigned char secret[64], noise[1024];
	size_t n = cookie(secret, sizeof secret), at = begin('h');

	if (getrandom(noise, sizeof noise, 0) != sizeof noise)
		memset(noise, (int)now(), sizeof noise);
	put32(&out, (uint32_t)((persist ? 1 : 0) | (handedover ? 2 : 0)));
	put32(&out, (uint32_t)n);
	put(&out, secret, n);
	put(&out, noise, sizeof noise);
	puttext(&out, runtime);
	puttext(&out, ipcpath);
	put32(&out, (uint32_t)state.len);
	put(&out, state.data, state.len);
	end(at);
	greeted = 1;
}

static void
launchinfo(uint32_t id, pid_t pid)
{
	Launch l;
	size_t at = begin('l');
	int i;

	launchread(pid, &l);
	put32(&out, id);
	put32(&out, (uint32_t)l.npids);
	for (i = 0; i < l.npids; i++)
		put32(&out, (uint32_t)l.pids[i]);
	puttext(&out, l.placement);
	puttext(&out, l.token);
	puttext(&out, l.label);
	puttext(&out, l.policy);
	puttext(&out, l.window);
	end(at);
	launchfree(&l);
}

/* Every saved window: "<monitor>/<workspace>/<file>", then what it says. */
static void
session(void)
{
	char a[PATHMAX], b[PATHMAX], c[PATHMAX], rel[PATHMAX], *data, *ext;
	struct dirent *m, *t, *f;
	DIR *dm, *dt, *df;
	size_t at = begin('s'), len;

	if ((dm = opendir(runtime))) {
		while ((m = readdir(dm))) {
			const char *x = m->d_name;
			if (*x == '-')
				x++;
			if (!isdigit((unsigned char)*x)
			|| !withpath(a, sizeof a, "%s/%s", runtime, m->d_name) || !(dt = opendir(a)))
				continue;
			while ((t = readdir(dt))) {
				if (!isdigit((unsigned char)t->d_name[0])
				|| !withpath(b, sizeof b, "%s/%s", a, t->d_name) || !(df = opendir(b)))
					continue;
				withpath(rel, sizeof rel, "%s/%s/", m->d_name, t->d_name);
				puttext(&out, rel); /* the workspace itself, even if empty */
				put32(&out, 0);
				while ((f = readdir(df))) {
					if (!(ext = strrchr(f->d_name, '.')) || strcmp(ext, ".save")
					|| !withpath(c, sizeof c, "%s/%s", b, f->d_name)
					|| !withpath(rel, sizeof rel, "%s/%s/%s", m->d_name, t->d_name, f->d_name)
					|| !(data = readwhole(c, 16384, &len)))
						continue;
					puttext(&out, rel);
					put32(&out, (uint32_t)len);
					put(&out, data, len);
					free(data);
				}
				closedir(df);
			}
			closedir(dt);
		}
		closedir(dm);
	}
	end(at);
}

static void
font(double dpi, const char *name)
{
	int ascent = 0, height = 0;
	size_t at;

	if (!fontopen(name, dpi, &ascent, &height))
		note("cannot open the font '%s'", name);
	at = begin('f');
	put32(&out, (uint32_t)ascent);
	put32(&out, (uint32_t)height);
	end(at);
}

static void
glyph(uint32_t c)
{
	Glyph g;
	size_t at = begin('g');

	glyphread(c, &g);
	put32(&out, c);
	put32(&out, (uint32_t)g.kind);
	put32(&out, (uint32_t)g.advance);
	put32(&out, (uint32_t)g.left);
	put32(&out, (uint32_t)g.top);
	put32(&out, (uint32_t)g.w);
	put32(&out, (uint32_t)g.h);
	put32(&out, (uint32_t)g.ascent);
	put32(&out, (uint32_t)g.height);
	if (g.kind)
		put(&out, g.pixels, (size_t)g.w * (size_t)g.h * (g.kind == 2 ? 4 : 1));
	end(at);
	free(g.pixels);
}

/* Paths and data arrive as text ending in a zero byte. */
static const char *
text(const char **p, const char *stop)
{
	const char *s = *p, *z = memchr(s, 0, (size_t)(stop - s));

	if (!z) {
		*p = stop;
		return "";
	}
	*p = z + 1;
	return s;
}

static uint32_t
number(const char **p, const char *stop)
{
	uint32_t v = 0;

	if (stop - *p >= 4) {
		memcpy(&v, *p, 4);
		*p += 4;
	} else
		*p = stop;
	return v;
}

static void
request(const char *p, size_t len)
{
	const char *stop = p + len, *a, *b;
	char op;
	uint32_t id, v;
	pid_t pid;
	size_t at;

	if (!len)
		return;
	op = *p++;
	switch (op) {
	case 'h': hello(); break;
	case 'l':
		id = number(&p, stop);
		launchinfo(id, (pid_t)number(&p, stop));
		break;
	case 'x':
		id = number(&p, stop);
		a = text(&p, stop);
		b = text(&p, stop);
		pid = startprogram(a, b);
		if (id) {
			at = begin('x');
			put32(&out, id);
			put32(&out, (uint32_t)(pid > 0 ? pid : 0));
			end(at);
		}
		break;
	case 'k':
		pid = (pid_t)number(&p, stop);
		v = number(&p, stop);
		if (pid > 1 && pid != getpid() && pid != holder)
			kill(pid, (int)v);
		break;
	case 'w': a = text(&p, stop); filewrite(a, p, (size_t)(stop - p)); break;
	case 'm': filemkdir(text(&p, stop)); break;
	case 'r': a = text(&p, stop); filerename(a, text(&p, stop)); break;
	case 'u': fileunlink(text(&p, stop)); break;
	case 'd': fileremovetree(text(&p, stop)); break;
	case 'p': a = text(&p, stop); fileprune(a, p, (size_t)(stop - p)); break;
	case 's': session(); break;
	case 'f': v = number(&p, stop); font(v / 1000.0, text(&p, stop)); break;
	case 'g': glyph(number(&p, stop)); break;
	case 'o': filelog(p, (size_t)(stop - p)); break;
	case 'S': state.len = 0; put(&state, p, (size_t)(stop - p)); break;
	case 'q': finished = 1; break;
	case 'R': managing = everran = 1; break;
	default: note("unknown request %d from the program", op);
	}
}

static void
drop(void)
{
	if (client >= 0)
		close(client);
	client = -1;
	in.len = out.len = 0;
}

static void
serve(void)
{
	ssize_t n;
	size_t at = 0;
	uint32_t len;

	for (;;) {
		room(&in, 65536);
		n = recv(client, in.data + in.len, in.cap - in.len, 0);
		if (n > 0) {
			in.len += (size_t)n;
			continue;
		}
		if (n < 0 && errno == EINTR)
			continue;
		if (n < 0 && (errno == EAGAIN || errno == EWOULDBLOCK))
			break;
		n = 0;
		break;
	}
	while (in.len - at >= 4) {
		memcpy(&len, in.data + at, 4);
		if (len > FRAMEMAX) {
			note("a request of %u bytes makes no sense", len);
			drop();
			return;
		}
		if (in.len - at - 4 < len)
			break;
		request(in.data + at + 4, len);
		at += 4 + len;
	}
	if (at) {
		memmove(in.data, in.data + at, in.len - at);
		in.len -= at;
	}
	if (n == 0)
		drop();
}

static void
flushout(void)
{
	size_t sent = 0;
	ssize_t n;

	while (client >= 0 && sent < out.len) {
		n = send(client, out.data + sent, out.len - sent, MSG_NOSIGNAL);
		if (n > 0)
			sent += (size_t)n;
		else if (n < 0 && errno == EINTR)
			continue;
		else
			break;
	}
	if (sent) {
		memmove(out.data, out.data + sent, out.len - sent);
		out.len -= sent;
	}
}

/* --- the C! program's process --- */

static void
startholder(void)
{
	char good[PATHMAX];
	const char *dir = program;
	sigset_t none;

	if (badstarts >= 2) {
		goodpath(good, sizeof good);
		if (isprogram(good)) {
			note("starting the last source that worked");
			dir = good;
		}
	}
	greeted = managing = 0;
	holderstart = now();
	if ((holder = fork()) < 0)
		die("cannot fork");
	if (holder)
		return;
	prctl(PR_SET_PDEATHSIG, SIGTERM);
	setrlimit(RLIMIT_CORE, &(struct rlimit){ 0 }); /* a crash must not wait for a core dump */
	sigemptyset(&none);
	sigprocmask(SIG_SETMASK, &none, NULL);
	signal(SIGPIPE, SIG_DFL);
	execl(cbang(), "cbang", "--headless", "--fps", "2000", "--many", dir, "--", sockpath, (char *)NULL);
	fprintf(stderr, "cbwm: cannot run %s: %s\n", cbang(), strerror(errno));
	_exit(127);
}

static void
holderended(int status)
{
	uint64_t lived = now() - holderstart;

	drop();
	holder = 0;
	if (finished || ending)
		return;
	if (WIFSIGNALED(status))
		note("the program ended by signal %d after %llu ms", WTERMSIG(status), (unsigned long long)lived);
	else
		note("the program ended with %d after %llu ms", WEXITSTATUS(status), (unsigned long long)lived);
	badstarts = managing && lived >= 10000 ? 0 : badstarts + 1;
	if (badstarts > 4) {
		note("giving up: the program does not start");
		filesstop();
		exit(1);
	}
	if (everran)
		handedover = 1; /* the windows are there already */
	if (badstarts > 1)
		usleep(200000);
	startholder();
}

static void
opensocket(void)
{
	struct sockaddr_un addr = { .sun_family = AF_UNIX };

	unlink(sockpath);
	listener = socket(AF_UNIX, SOCK_STREAM | SOCK_CLOEXEC | SOCK_NONBLOCK, 0);
	strcpy(addr.sun_path, sockpath);
	umask(077);
	if (listener < 0 || bind(listener, (struct sockaddr *)&addr, sizeof addr) < 0 || listen(listener, 4) < 0)
		die("cannot listen at %s: %s", sockpath, strerror(errno));
	umask(022);
}

static void
acceptclient(void)
{
	struct ucred who;
	socklen_t len = sizeof who;
	int fd = accept4(listener, NULL, NULL, SOCK_CLOEXEC | SOCK_NONBLOCK);

	if (fd < 0)
		return;
	/* one program, ours: a stranger gets nothing */
	if (getsockopt(fd, SOL_SOCKET, SO_PEERCRED, &who, &len) < 0 || who.uid != getuid() || who.pid != holder) {
		close(fd);
		return;
	}
	drop();
	client = fd;
}

/* A new build of the starter itself: hand it the state and become it. */
static void
become(void)
{
	char path[PATHMAX];
	FILE *f;

	filesstop();
	withpath(path, sizeof path, "%s/handover", socketdir);
	unlink(path);
	if ((f = fopen(path, "wx"))) {
		fwrite(state.data, 1, state.len, f);
		fclose(f);
		setenv("CBWM_HANDOVER", path, 1);
	}
	setenv("DWM_RESTART", "1", 1);
	args[0] = "cbwm";
	execv(exepath, args);
	note("cannot start %s again: %s", exepath, strerror(errno));
	die("restart failed");
}

/* Where the session, the log and the running program are. */
void
setruntime(void)
{
	const char *rt = getenv("DWM_RUNTIME_DIR");

	nested = rt && *rt;
	if (nested)
		withpath(runtime, sizeof runtime, "%s", rt);
	else
		withpath(runtime, sizeof runtime, "%s/.runtime/cbwm", home());
	if (!withpath(program, sizeof program, "%s/program", runtime))
		die("the path to %s is too long", runtime);
}

static void
setpaths(void)
{
	const char *xdg = getenv("XDG_RUNTIME_DIR"), *over = getenv("DWM_IPC_SOCKET");
	char display[64], path[PATHMAX], old[PATHMAX], pid[24];
	struct stat st;
	int fd;

	displayname(display, sizeof display);
	setruntime();
	/* take over dwm's sessions; the link lets dwm take them back */
	withpath(old, sizeof old, "%s/.runtime/dwm", home());
	if (!nested && lstat(runtime, &st) != 0 && lstat(old, &st) == 0 && S_ISDIR(st.st_mode)
	&& rename(old, runtime) == 0 && symlink("cbwm", old) != 0)
		fprintf(stderr, "cbwm: cannot link %s\n", old);
	if (!makedirs(runtime))
		die("cannot make %s: %s", runtime, strerror(errno));
	if (persist && !handedover) {
		withpath(path, sizeof path, "%s-backup", runtime);
		removetree(path);
		copysessions(runtime, path);
	}
	withpath(path, sizeof path, "%s/cbwm.log", runtime);
	withpath(old, sizeof old, "%s/cbwm.log.1", runtime);
	if (!handedover)
		rename(path, old);
	if ((fd = open(path, O_WRONLY | O_CREAT | O_APPEND | O_CLOEXEC, 0600)) >= 0) {
		dup2(fd, STDOUT_FILENO);
		dup2(fd, STDERR_FILENO);
		close(fd);
	}
	withpath(path, sizeof path, "%s/pid", runtime);
	snprintf(pid, sizeof pid, "%d\n", (int)getpid());
	writeto(path, pid, strlen(pid), 0600);
	withpath(socketdir, sizeof socketdir, "%s", xdg && *xdg ? xdg : nested ? runtime : "/tmp");
	if (!withpath(sockpath, sizeof sockpath, "%s/cbwm-%s.starter", socketdir, display))
		die("the path to %s is too long", socketdir);
	if (over && *over ? !withpath(ipcpath, sizeof ipcpath, "%s", over)
	                  : !withpath(ipcpath, sizeof ipcpath, "%s/dwm-%s.sock", xdg && *xdg ? xdg : "/tmp", display))
		die("the path to the IPC socket is too long");
	findprogram();
}

static const char usage[] =
	"cbwm [-p|--persist]  manage the windows of $DISPLAY; with -p, bring back those of last time\n"
	"cbwm -v              the version\n"
	"\n"
	"The running one:\n"
	"cbwm apply           bring in the source as it is now (~/.config/cbwm/changeable)\n"
	"cbwm undo            the version before the last apply; again to return\n"
	"cbwm check           compile the source only\n"
	"cbwm restart         start again from the installed binary, windows stay\n"
	"cbwm log             what it wrote since it was started\n"
	"cbwm status|errors|perf|dump [NAME ...]  as `cbang` does for the running program\n";

int
main(int argc, char *argv[])
{
	struct pollfd fds[3];
	struct signalfd_siginfo sig;
	char *handover, good[PATHMAX], from[PATHMAX], to[PATHMAX];
	sigset_t mask;
	int i, sigs, status, saved = 0;
	ssize_t n;
	pid_t pid;

	if (argc > 1 && argv[1][0] != '-') {
		if ((status = command(argc - 1, argv + 1)) < 0)
			fputs(usage, stderr);
		return status < 0 ? 1 : status;
	}
	for (i = 1; i < argc; i++) {
		if (!strcmp(argv[i], "-v")) {
			puts("cbwm-1.0");
			return 0;
		} else if (!strcmp(argv[i], "-p") || !strcmp(argv[i], "--persist"))
			persist = 1;
		else {
			fputs(usage, !strcmp(argv[i], "-h") || !strcmp(argv[i], "--help") ? stdout : stderr);
			return strcmp(argv[i], "-h") && strcmp(argv[i], "--help");
		}
	}
	args = argv;
	n = readlink("/proc/self/exe", exepath, sizeof exepath - 1);
	exepath[n > 0 ? n : 0] = '\0';
	handedover = getenv("DWM_RESTART") != NULL;
	setpaths();
	if ((handover = getenv("CBWM_HANDOVER"))) {
		state.data = readwhole(handover, FRAMEMAX, &state.len);
		state.cap = state.data ? state.len : 0;
		unlink(handover);
	}
	unsetenv("CBWM_HANDOVER"); /* not for the programs started from here */
	unsetenv("DWM_RESTART");

	sigemptyset(&mask);
	sigaddset(&mask, SIGTERM);
	sigaddset(&mask, SIGINT);
	sigaddset(&mask, SIGHUP);
	sigaddset(&mask, SIGUSR1);
	sigaddset(&mask, SIGCHLD);
	sigprocmask(SIG_BLOCK, &mask, NULL);
	signal(SIGPIPE, SIG_IGN);
	signal(SIGCHLD, SIG_DFL); /* dwm, which this can take over from, ignores it */
	sigs = signalfd(-1, &mask, SFD_CLOEXEC | SFD_NONBLOCK);
	filesstart();
	opensocket();
	startholder();
	while (holder) {
		int timeout = -1;

		if (!saved && managing && badstarts < 2) {
			uint64_t lived = now() - holderstart;
			timeout = lived >= 10000 ? 0 : (int)(10000 - lived);
		}
		fds[0] = (struct pollfd){ .fd = sigs, .events = POLLIN };
		fds[1] = (struct pollfd){ .fd = listener, .events = POLLIN };
		fds[2] = (struct pollfd){ .fd = client, .events = (short)(POLLIN | (out.len ? POLLOUT : 0)) };
		if (poll(fds, 3, timeout) < 0)
			continue;
		if (fds[2].revents)
			serve();
		if (fds[1].revents)
			acceptclient();
		while (read(sigs, &sig, sizeof sig) == sizeof sig) {
			if (sig.ssi_signo == SIGCHLD) {
				while ((pid = waitpid(-1, &status, WNOHANG)) > 0)
					if (pid == holder) {
						if (client >= 0)
							serve(); /* its last words */
						if (reexec)
							become();
						holderended(status);
					}
			} else if (sig.ssi_signo == SIGUSR1) {
				if (client >= 0 && !reexec)
					end(begin('r'));
				else
					kill(holder, SIGTERM);
				reexec = 1;
			} else {
				/* asked twice, or not listening yet: end it from here */
				if (client >= 0 && !ending)
					end(begin('t'));
				else
					finished = 1, kill(holder, SIGTERM);
				ending = 1;
			}
		}
		flushout();
		if (!saved && managing && badstarts < 2 && now() - holderstart >= 10000) {
			/* ten seconds without falling over: remember this source */
			goodpath(good, sizeof good);
			withpath(from, sizeof from, "%s/changeable", program);
			withpath(to, sizeof to, "%s/changeable", good);
			removetree(to);
			copytree(from, to);
			/* what was compiled is kept by its content, so one place does for both */
			withpath(from, sizeof from, "%s/binary", good);
			withpath(to, sizeof to, "%s/binary", program);
			removetree(from);
			if (symlink(to, from) != 0)
				note("cannot link %s", from);
			saved = 1;
		}
	}
	filesstop();
	unlink(sockpath);
	return !everran && !ending; /* it never managed anything, and nobody stopped it */
}
