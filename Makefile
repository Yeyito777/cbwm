PREFIX ?= /usr/local
CC ?= cc
CBANG ?= $(shell realpath `command -v cbang`)
CFLAGS ?= -O2
CFLAGS += -std=c11 -Wall -Wextra -Wno-unused-parameter -DPREFIX='"$(PREFIX)"' `pkg-config --cflags freetype2 fontconfig`
LDLIBS = `pkg-config --libs freetype2 fontconfig` -lm -lpthread
STARTER = $(wildcard starter/*.c)

cbwm: $(STARTER) starter/starter.h Makefile
	$(CC) $(CFLAGS) -o $@ $(STARTER) $(LDFLAGS) $(LDLIBS)

# The binary, the source to begin with, and the cbang it was tested with.
install: cbwm
	install -d -m 755 $(DESTDIR)$(PREFIX)/bin $(DESTDIR)$(PREFIX)/lib/cbwm $(DESTDIR)$(PREFIX)/share/cbwm $(DESTDIR)$(PREFIX)/share/cbwm/changeable
	install -m 755 cbwm scripts/* $(DESTDIR)$(PREFIX)/bin
	install -m 755 $(CBANG) $(DESTDIR)$(PREFIX)/lib/cbwm/cbang
	rm -f $(DESTDIR)$(PREFIX)/share/cbwm/changeable/*
	install -m 644 wm/changeable/* $(DESTDIR)$(PREFIX)/share/cbwm/changeable

uninstall:
	rm -f $(DESTDIR)$(PREFIX)/bin/cbwm $(addprefix $(DESTDIR)$(PREFIX)/bin/,$(notdir $(wildcard scripts/*)))
	rm -rf $(DESTDIR)$(PREFIX)/lib/cbwm $(DESTDIR)$(PREFIX)/share/cbwm

test: cbwm
	python3 test/test_wm.py

clean:
	rm -f cbwm

.PHONY: install uninstall test clean
