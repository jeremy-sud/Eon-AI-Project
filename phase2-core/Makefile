CC = gcc
CFLAGS = -Wall -Wextra -O2 -I libAeon
LIBS = -lm

all: aeon_demo

aeon_demo: libAeon/demo.c libAeon/libAeon.c
	$(CC) $(CFLAGS) -o aeon_demo libAeon/demo.c libAeon/libAeon.c $(LIBS)

test:
	$(CC) $(CFLAGS) -o test_core tests/test_core.c libAeon/libAeon.c $(LIBS)
	./test_core
	$(CC) $(CFLAGS) -o test_roadmap_c tests/test_roadmap_c.c libAeon/libAeon.c libAeon/libAeon_rls_ud.c libAeon/libAeon_bfp.c $(LIBS)
	./test_roadmap_c

clean:
	rm -f aeon_demo test_core test_roadmap_c
