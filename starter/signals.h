/* Shared by the starter and the synchronous shutdown test. */
static void
drain_signals(int sigs)
{
	struct signalfd_siginfo sig;
	pid_t pid;
	int status;

	/* A queued request after holderended cleared holder would signal the process group. */
	while (holder > 0 && read(sigs, &sig, sizeof sig) == sizeof sig) {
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
}
