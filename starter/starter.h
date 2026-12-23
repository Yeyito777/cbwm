/* cbwm's starter: the part of the window manager that is not C!.
 *
 * It runs the C! program (wm/) and does for it what C! programs cannot do by
 * themselves: start programs, read /proc, write files without making the
 * window manager wait, and turn fonts into pixels. All decisions are made in
 * wm/changeable/. */
#include <stddef.h>
#include <stdint.h>
#include <sys/types.h>

#define PATHMAX 4096

/* main.c */
void die(const char *fmt, ...);
void note(const char *fmt, ...);
int withpath(char *out, size_t size, const char *fmt, ...);

/* files.c: one worker thread does every write, in order */
void filesstart(void);
void filesstop(void);
void filewrite(const char *path, const char *data, size_t len);
void filemkdir(const char *path);
void filerename(const char *from, const char *to);
void fileunlink(const char *path);
void fileremovetree(const char *path);
void fileprune(const char *dir);
void filelog(const char *text, size_t len);
int makedirs(const char *path);
int copytree(const char *from, const char *to);
int removetree(const char *path);
char *readwhole(const char *path, size_t limit, size_t *len);

/* process.c */
#define ANCESTORS 25
typedef struct {
	pid_t pids[ANCESTORS]; /* the process itself first */
	int npids;
	char *placement, *token, *label, *policy, *window;
} Launch;
void launchread(pid_t pid, Launch *launch);
void launchfree(Launch *launch);
pid_t startprogram(const char *dir, const char *command);

/* glyphs.c */
typedef struct {
	int kind;    /* 0 nothing to draw, 1 coverage, 2 colour (BGRA, premultiplied) */
	int advance, left, top, w, h;
	int ascent, height; /* of the font it came from */
	unsigned char *pixels; /* w * h * (kind == 2 ? 4 : 1) */
} Glyph;
int fontopen(const char *name, double dpi, int *ascent, int *height);
void glyphread(uint32_t codepoint, Glyph *glyph);
