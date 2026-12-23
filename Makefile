PREFIX ?= /usr/local
CC ?= cc
CFLAGS ?= -O2
CFLAGS += -std=c11 -Wall -Wextra -Wno-unused-parameter -DPREFIX='"$(PREFIX)"' `pkg-config --cflags freetype2 fontconfig`
LDLIBS = `pkg-config --libs freetype2 fontconfig` -lm -lpthread
STARTER = $(wildcard starter/*.c)

cbwm: $(STARTER) starter/starter.h Makefile
	$(CC) $(CFLAGS) -o $@ $(STARTER) $(LDFLAGS) $(LDLIBS)

clean:
	rm -f cbwm

.PHONY: clean
