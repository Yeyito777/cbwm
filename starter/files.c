/* Files. The disk of a busy machine can take half a second to answer, so
 * nothing the window manager waits for goes near it: one thread does the
 * writes, in the order they were asked for. */
#define _GNU_SOURCE
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <pthread.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

#include "starter.h"

enum { Write, Mkdir, Rename, Unlink, RemoveTree, Prune, Log };

typedef struct Job Job;
struct Job {
	int type;
	char *path, *arg; /* contents or new name */
	size_t len;
	Job *prev, *next;
};

static pthread_mutex_t lock = PTHREAD_MUTEX_INITIALIZER;
static pthread_cond_t ready = PTHREAD_COND_INITIALIZER;
static pthread_t worker;
static Job *head, *tail;
static int threaded, stopping;

char *
readwhole(const char *path, size_t limit, size_t *len)
{
	char *buf = NULL, *grown;
	size_t used = 0, cap = 4096;
	ssize_t n;
	int fd;

	if ((fd = open(path, O_RDONLY | O_CLOEXEC)) < 0)
		return NULL;
	if (!(buf = malloc(cap + 1)))
		goto fail;
	for (;;) {
		if (used == cap) {
			if (cap >= limit)
				break;
			cap *= 2;
			if (!(grown = realloc(buf, cap + 1)))
				goto fail;
			buf = grown;
		}
		n = read(fd, buf + used, cap - used);
		if (n < 0 && errno == EINTR)
			continue;
		if (n < 0)
			goto fail;
		if (n == 0)
			break;
		used += (size_t)n;
	}
	close(fd);
	buf[used] = '\0';
	if (len)
		*len = used;
	return buf;
fail:
	free(buf);
	close(fd);
	return NULL;
}

int
makedirs(const char *path)
{
	char part[PATHMAX], *p;

	if (!withpath(part, sizeof part, "%s", path))
		return 0;
	for (p = part + 1; *p; p++)
		if (*p == '/') {
			*p = '\0';
			mkdir(part, 0700);
			*p = '/';
		}
	return mkdir(part, 0700) == 0 || errno == EEXIST;
}

int
writeto(const char *path, const char *data, size_t len, mode_t mode)
{
	size_t off = 0;
	ssize_t n;
	int fd;

	if ((fd = open(path, O_WRONLY | O_CREAT | O_TRUNC | O_CLOEXEC, mode)) < 0)
		return 0;
	while (off < len) {
		if ((n = write(fd, data + off, len - off)) < 0) {
			if (errno == EINTR)
				continue;
			break;
		}
		off += (size_t)n;
	}
	return close(fd) == 0 && off == len;
}

int
removetree(const char *path)
{
	char sub[PATHMAX];
	struct dirent *ent;
	struct stat st;
	DIR *d;

	if (lstat(path, &st) != 0)
		return 0;
	if (!S_ISDIR(st.st_mode))
		return unlink(path) == 0;
	if ((d = opendir(path))) {
		while ((ent = readdir(d)))
			if (strcmp(ent->d_name, ".") && strcmp(ent->d_name, "..")
			&& withpath(sub, sizeof sub, "%s/%s", path, ent->d_name))
				removetree(sub);
		closedir(d);
	}
	return rmdir(path) == 0;
}

int
copytree(const char *from, const char *to)
{
	char a[PATHMAX], b[PATHMAX], *data;
	struct dirent *ent;
	struct stat st;
	size_t len;
	DIR *d;
	int ok = 1;

	if (stat(from, &st) != 0)
		return 0;
	if (S_ISREG(st.st_mode)) {
		if (!(data = readwhole(from, 256U * 1024U * 1024U, &len)))
			return 0;
		ok = writeto(to, data, len, st.st_mode & 0777);
		free(data);
		return ok;
	}
	if (!S_ISDIR(st.st_mode))
		return 1; /* sockets and the like stay where they are */
	if (!makedirs(to) || !(d = opendir(from)))
		return 0;
	while ((ent = readdir(d)))
		if (strcmp(ent->d_name, ".") && strcmp(ent->d_name, "..")
		&& withpath(a, sizeof a, "%s/%s", from, ent->d_name)
		&& withpath(b, sizeof b, "%s/%s", to, ent->d_name))
			ok &= copytree(a, b);
	closedir(d);
	return ok;
}

/* The saved windows in a runtime directory, without the rest of what is there. */
void
copysessions(const char *from, const char *to)
{
	char a[PATHMAX], b[PATHMAX];
	struct dirent *ent;
	DIR *d;

	if (!makedirs(to) || !(d = opendir(from)))
		return;
	while ((ent = readdir(d)))
		if (strchr("-0123456789", ent->d_name[0]) && strchr(ent->d_name, 'x')
		&& withpath(a, sizeof a, "%s/%s", from, ent->d_name)
		&& withpath(b, sizeof b, "%s/%s", to, ent->d_name))
			copytree(a, b);
	closedir(d);
}

/* Replace the file in one step: a reader sees the old one or the new one. */
static void
replace(const char *path, const char *data, size_t len)
{
	char tmp[PATHMAX];

	/* the name must not end in .save, or a restore would read it */
	if (!withpath(tmp, sizeof tmp, "%s.tmp", path))
		return;
	if (!writeto(tmp, data, len, 0600) || rename(tmp, path) < 0) {
		fprintf(stderr, "cbwm: write '%s': %s\n", path, strerror(errno));
		unlink(tmp);
	}
}

/* Forget the windows whose programs are gone. */
static void
prune(const char *dir, const char *keep, size_t len)
{
	char path[PATHMAX];
	const char *ext, *k;
	struct dirent *ent;
	DIR *d;

	if (!(d = opendir(dir)))
		return;
	while ((ent = readdir(d))) {
		if (!(ext = strrchr(ent->d_name, '.')) || strcmp(ext, ".save"))
			continue;
		if (!withpath(path, sizeof path, "%s/%s", dir, ent->d_name))
			continue;
		for (k = keep; k < keep + len && strcmp(k, path); k += strlen(k) + 1)
			;
		if (k >= keep + len)
			unlink(path);
	}
	closedir(d);
}

static void
perform(const Job *job)
{
	switch (job->type) {
	case Write:      replace(job->path, job->arg, job->len); break;
	case Mkdir:      mkdir(job->path, 0700); break;
	case Rename:     rename(job->path, job->arg); break;
	case Unlink:     unlink(job->path); break;
	case RemoveTree: removetree(job->path); break;
	case Prune:      prune(job->path, job->arg, job->len); break;
	case Log:        if (write(STDERR_FILENO, job->path, strlen(job->path))) {} break;
	}
}

static char *
copied(const char *s, size_t len)
{
	char *p = malloc(len + 1);

	if (!p)
		die("out of memory");
	memcpy(p, s, len);
	p[len] = '\0';
	return p;
}

static void
submit(int type, const char *path, size_t pathlen, const char *arg, size_t len)
{
	Job *job;

	pthread_mutex_lock(&lock);
	/* A newer write replaces a queued one for the same file, unless something
	 * that could have moved or removed that file was queued in between. */
	if (type == Write)
		for (job = tail; job && (job->type == Write || job->type == Log); job = job->prev)
			if (job->type == Write && !strcmp(job->path, path)) {
				free(job->arg);
				job->arg = copied(arg, len);
				job->len = len;
				pthread_mutex_unlock(&lock);
				return;
			}
	if (!(job = calloc(1, sizeof *job)))
		die("out of memory");
	job->type = type;
	job->path = copied(path, pathlen);
	job->arg = arg ? copied(arg, len) : NULL;
	job->len = len;
	job->prev = tail;
	if (tail)
		tail->next = job;
	else
		head = job;
	tail = job;
	pthread_cond_signal(&ready);
	pthread_mutex_unlock(&lock);
}

static void *
work(void *unused)
{
	Job *job;

	(void)unused;
	pthread_mutex_lock(&lock);
	for (;;) {
		while (!head && !stopping)
			pthread_cond_wait(&ready, &lock);
		if (!(job = head))
			break;
		if ((head = job->next))
			head->prev = NULL;
		else
			tail = NULL;
		pthread_mutex_unlock(&lock);
		perform(job);
		free(job->path);
		free(job->arg);
		free(job);
		pthread_mutex_lock(&lock);
	}
	pthread_mutex_unlock(&lock);
	return NULL;
}

void
filesstart(void)
{
	sigset_t all, old;

	sigfillset(&all); /* signals belong to the main thread */
	pthread_sigmask(SIG_SETMASK, &all, &old);
	stopping = 0;
	threaded = pthread_create(&worker, NULL, work, NULL) == 0;
	pthread_sigmask(SIG_SETMASK, &old, NULL);
	if (!threaded)
		die("cannot start a thread");
}

/* Returns once everything asked for is on its way to the disk. */
void
filesstop(void)
{
	if (!threaded)
		return;
	pthread_mutex_lock(&lock);
	stopping = 1;
	pthread_cond_signal(&ready);
	pthread_mutex_unlock(&lock);
	pthread_join(worker, NULL);
	threaded = 0;
}

void filewrite(const char *path, const char *data, size_t len) { submit(Write, path, strlen(path), data, len); }
void filemkdir(const char *path) { submit(Mkdir, path, strlen(path), NULL, 0); }
void filerename(const char *from, const char *to) { submit(Rename, from, strlen(from), to, strlen(to)); }
void fileunlink(const char *path) { submit(Unlink, path, strlen(path), NULL, 0); }
void fileremovetree(const char *path) { submit(RemoveTree, path, strlen(path), NULL, 0); }
void fileprune(const char *dir, const char *keep, size_t len) { submit(Prune, dir, strlen(dir), keep, len); }
void filelog(const char *text, size_t len) { submit(Log, text, len, NULL, 0); }
