/* cbwm COMMAND: change the running window manager. */
#define _GNU_SOURCE
#include <errno.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <sys/wait.h>
#include <unistd.h>

#include "starter.h"

static int
run(const char *command, const char *dir, char **more)
{
	const char *argv[32] = { "cbang", command, dir };
	int n = 3, status;
	pid_t pid;

	while (more && *more && n < 31)
		argv[n++] = *more++;
	fflush(stdout);
	if ((pid = fork()) == 0) {
		execv(cbang(), (char **)argv);
		fprintf(stderr, "cbwm: cannot run %s: %s\n", cbang(), strerror(errno));
		_exit(127);
	}
	if (pid < 0 || waitpid(pid, &status, 0) < 0)
		return 127;
	return WIFEXITED(status) ? WEXITSTATUS(status) : 127;
}

static pid_t
running(void)
{
	char path[PATHMAX], *text;
	pid_t pid;

	withpath(path, sizeof path, "%s/pid", runtime);
	if (!(text = readwhole(path, 64, NULL)))
		return 0;
	pid = (pid_t)atoi(text);
	free(text);
	return pid > 1 && kill(pid, 0) == 0 ? pid : 0;
}

/* Put a copy of `from` in place as the source of `dir`, in one step. */
static int
install(const char *from, const char *dir)
{
	char fresh[PATHMAX], now[PATHMAX], old[PATHMAX];

	withpath(fresh, sizeof fresh, "%s/changeable.new", dir);
	withpath(old, sizeof old, "%s/changeable.old", dir);
	withpath(now, sizeof now, "%s/changeable", dir);
	removetree(fresh);
	removetree(old);
	if (!makedirs(dir) || !copytree(from, fresh))
		return 0;
	if (rename(now, old) != 0 && errno != ENOENT)
		return 0;
	if (rename(fresh, now) != 0)
		return 0;
	removetree(old);
	return 1;
}

/* Whether the running program has returned an Error since its last change. */
static int
failing(void)
{
	char line[256] = "", cmd[2 * PATHMAX];
	FILE *f;

	if (!withpath(cmd, sizeof cmd, "'%s' errors '%s' 2>&1", cbang(), program) || !(f = popen(cmd, "r")))
		return 0;
	if (!fgets(line, sizeof line, f))
		line[0] = '\0';
	while (fgetc(f) != EOF)
		;
	pclose(f);
	return strstr(line, "uncaught Error") && strncmp(line, "no ", 3);
}

static int
swapin(const char *from)
{
	if (!install(from, program)) {
		fprintf(stderr, "cbwm: cannot copy %s to %s: %s\n", from, program, strerror(errno));
		return 1;
	}
	if (!running())
		return run("build", program, NULL);
	return run("apply", program, NULL) || failing();
}

static int
apply(void)
{
	char source[PATHMAX], from[PATHMAX], now[PATHMAX], before[PATHMAX], previous[PATHMAX];
	int r;

	findsource(source, sizeof source);
	if ((r = run("check", source, NULL)))
		return r;
	withpath(from, sizeof from, "%s/changeable", source);
	withpath(now, sizeof now, "%s/changeable", program);
	withpath(previous, sizeof previous, "%s/previous", runtime);
	withpath(before, sizeof before, "%s/changeable", previous);
	if (isprogram(program) && !install(now, previous)) {
		fprintf(stderr, "cbwm: cannot copy %s to %s: %s\n", now, before, strerror(errno));
		return 1;
	}
	if (!(r = swapin(from)) || !isprogram(previous))
		return r;
	fputs("cbwm: going back to the version before it\n", stderr);
	swapin(before);
	return r;
}

static int
undo(void)
{
	char now[PATHMAX], before[PATHMAX], previous[PATHMAX], aside[PATHMAX], kept[PATHMAX];
	int r;

	withpath(now, sizeof now, "%s/changeable", program);
	withpath(previous, sizeof previous, "%s/previous", runtime);
	withpath(before, sizeof before, "%s/changeable", previous);
	withpath(aside, sizeof aside, "%s/undone", runtime);
	withpath(kept, sizeof kept, "%s/changeable", aside);
	if (!isprogram(previous)) {
		fputs("cbwm: nothing was applied before this version\n", stderr);
		return 1;
	}
	if (!install(now, aside))
		return 1;
	r = swapin(before);
	install(kept, previous); /* so that undoing again brings it back */
	removetree(aside);
	return r;
}

int
command(int argc, char *argv[])
{
	char source[PATHMAX], path[PATHMAX];
	pid_t pid;

	setruntime();
	if (!strcmp(argv[0], "apply") && argc == 1)
		return apply();
	if (!strcmp(argv[0], "undo") && argc == 1)
		return undo();
	if (!strcmp(argv[0], "check") && argc == 1) {
		findsource(source, sizeof source);
		return run("check", source, NULL);
	}
	if (!strcmp(argv[0], "restart") && argc == 1) {
		if (!(pid = running())) {
			fputs("cbwm: not running\n", stderr);
			return 1;
		}
		return kill(pid, SIGUSR1) != 0;
	}
	if (!strcmp(argv[0], "log") && argc == 1) {
		withpath(path, sizeof path, "%s/cbwm.log", runtime);
		execlp("cat", "cat", path, (char *)NULL);
		return 1;
	}
	if (!strcmp(argv[0], "status") || !strcmp(argv[0], "errors") || !strcmp(argv[0], "perf") || !strcmp(argv[0], "dump"))
		return run(argv[0], program, argv + 1);
	return -1;
}
