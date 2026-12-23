/* What /proc says about the processes behind windows, and starting programs. */
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/wait.h>
#include <unistd.h>

#include "starter.h"

#define MAXENV (4U * 1024U * 1024U)

static pid_t
parentof(pid_t pid)
{
	char path[64], *text, *p;
	int parent = 0;

	snprintf(path, sizeof path, "/proc/%d/stat", (int)pid);
	if (!(text = readwhole(path, 4096, NULL)))
		return 0;
	if ((p = strrchr(text, ')')) && p[1] && p[2])
		sscanf(p + 2, " %*c %d", &parent);
	free(text);
	return parent;
}

static char *
lookup(const char *env, size_t len, const char *key)
{
	const char *p, *end = env + len;
	size_t keylen = strlen(key), n;

	for (p = env; p < end; p += n + 1) {
		n = strnlen(p, (size_t)(end - p));
		if (n > keylen + 1 && !memcmp(p, key, keylen) && p[keylen] == '=')
			return strndup(p + keylen + 1, n - keylen - 1);
	}
	return NULL;
}

/* The process, its ancestors, and what the nearest of them was started with. */
void
launchread(pid_t pid, Launch *l)
{
	char path[64], *env;
	size_t len;

	memset(l, 0, sizeof *l);
	for (; pid > 1 && l->npids < ANCESTORS; pid = parentof(pid)) {
		l->pids[l->npids++] = pid;
		snprintf(path, sizeof path, "/proc/%d/environ", (int)pid);
		if (!(env = readwhole(path, MAXENV, &len)))
			continue;
		if (l->npids == 1)
			l->window = lookup(env, len, "WINDOWID");
		if (!l->placement)
			l->placement = lookup(env, len, "DWM_PLACEMENT_TOKEN");
		if (!l->token && (l->token = lookup(env, len, "DWM_AI_TOKEN"))) {
			l->label = lookup(env, len, "DWM_AI_LABEL");
			l->policy = lookup(env, len, "DWM_AI_POLICY");
		}
		free(env);
	}
}

void
launchfree(Launch *l)
{
	free(l->placement);
	free(l->token);
	free(l->label);
	free(l->policy);
	free(l->window);
}

/* Split a command into words if it needs nothing else of a shell. */
static int
words(const char *command, char *buf, size_t size, char **argv, int max)
{
	const char *p = command;
	char quote = 0, *out = buf, *end = buf + size - 1;
	int n = 0, inword = 0;

	for (; *p; p++) {
		if (out >= end)
			return 0;
		if (quote) {
			if (*p == quote)
				quote = 0;
			else if (quote == '"' && strchr("$`\\", *p))
				return 0;
			else
				*out++ = *p;
			continue;
		}
		if (*p == ' ' || *p == '\t') {
			if (inword)
				*out++ = '\0';
			inword = 0;
			continue;
		}
		if (strchr("|&;<>()$`\\*?[]{}!\n", *p) || (!inword && strchr("#~", *p)))
			return 0;
		if (*p == '=' && n <= 1)
			return 0; /* NAME=value command */
		if (!inword) {
			if (n >= max - 1)
				return 0;
			argv[n++] = out;
			inword = 1;
		}
		if (*p == '\'' || *p == '"')
			quote = *p;
		else
			*out++ = *p;
	}
	if (quote || !n)
		return 0;
	*out = '\0';
	argv[n] = NULL;
	return n;
}

pid_t
startprogram(const char *dir, const char *command)
{
	static const char *const builtin[] = { "cd", "export", "exec", "set", "unset", "eval", ".", "source", "if", "for", "while", "case", NULL };
	char buf[8192], *argv[128];
	int i, direct = words(command, buf, sizeof buf, argv, 128) > 0;
	sigset_t none;
	pid_t pid;

	for (i = 0; direct && builtin[i]; i++)
		if (!strcmp(argv[0], builtin[i]))
			direct = 0;
	if ((pid = fork()) != 0)
		return pid;
	setsid();
	sigemptyset(&none);
	sigprocmask(SIG_SETMASK, &none, NULL);
	signal(SIGCHLD, SIG_DFL);
	signal(SIGPIPE, SIG_DFL);
	if (*dir && chdir(dir) != 0)
		fprintf(stderr, "cbwm: cannot start in '%s': %s\n", dir, strerror(errno));
	if (direct)
		execvp(argv[0], argv);
	else
		execl("/bin/sh", "/bin/sh", "-c", command, (char *)NULL);
	fprintf(stderr, "cbwm: cannot start '%s': %s\n", command, strerror(errno));
	_exit(127);
}
