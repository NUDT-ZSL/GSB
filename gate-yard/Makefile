CC ?= gcc
CFLAGS ?= -std=c11 -D_GNU_SOURCE -O2 -g3 -Wall -Wextra -Wpedantic
CPPFLAGS ?= -Isrc
LDLIBS ?= -pthread -lm

SERVER_BIN := bin/gate-server
CLIENT_BIN := bin/gate-client
OBJECTS := src/gate_protocol.o src/gate_business.o

.PHONY: all clean

all: $(SERVER_BIN) $(CLIENT_BIN)

bin:
	mkdir -p bin

$(SERVER_BIN): src/server.o $(OBJECTS) | bin
	$(CC) $(CFLAGS) $(CPPFLAGS) -o $@ $^ $(LDLIBS)

$(CLIENT_BIN): src/client.o $(OBJECTS) | bin
	$(CC) $(CFLAGS) $(CPPFLAGS) -o $@ $^ $(LDLIBS)

src/%.o: src/%.c src/gate_protocol.h src/gate_business.h src/gate_runtime.h
	$(CC) $(CFLAGS) $(CPPFLAGS) -c $< -o $@

clean:
	rm -f src/*.o $(SERVER_BIN) $(CLIENT_BIN)
