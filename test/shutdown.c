/* Exercise shutdown without starting, waiting for or signalling any process. */
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <sys/types.h>
#include <sys/signalfd.h>
#include <sys/wait.h>

static int client = -1, ending, finished, reexec;
static pid_t holder, target;
static int pending, after_exit, sent;

static ssize_t
next_signal(int fd, void *buf, size_t size)
{
	struct signalfd_siginfo *sig = buf;

	if (!pending)
		return 0;
	sig->ssi_signo = pending;
	pending = pending == SIGCHLD ? after_exit : 0;
	return sizeof *sig;
}

static pid_t
reap(pid_t pid, int *status, int flags)
{
	*status = 0;
	return holder;
}

static int
record_signal(pid_t pid, int signo)
{
	if (signo != SIGTERM)
		exit(2);
	target = pid;
	sent++;
	return 0;
}

#define read next_signal
#define waitpid reap
#define kill record_signal
#define holderended(status) (holder = 0)
#define serve() exit(2)
#define become() exit(2)
#define end(frame) exit(2)
#include "signals.h"

int
main(void)
{
	int signals[] = { SIGTERM, SIGUSR1 };
	int failed = 0;

	for (int i = 0; i < 2; i++) {
		holder = 42;
		ending = 1;
		sent = reexec = 0;
		pending = SIGCHLD;
		after_exit = signals[i];
		drain_signals(-1);
		if (holder || sent || reexec) {
			fprintf(stderr, "after exit, signal %d: holder=%d sends=%d target=%d\n",
			        after_exit, holder, sent, target);
			failed = 1;
		}
	}
	/* A second termination request still reaches a live child. */
	holder = 42;
	sent = 0;
	pending = SIGTERM;
	drain_signals(-1);
	return failed || sent != 1 || target != holder;
}
