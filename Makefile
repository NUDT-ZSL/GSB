CC ?= gcc
MAKE ?= make

ROOT := $(patsubst %/,%,$(dir $(abspath $(lastword $(MAKEFILE_LIST)))))
BUILD_DIR := $(ROOT)/build
SERVER := $(BUILD_DIR)/workshop_server

CFLAGS ?= -std=c11 -O2 -Wall -Wextra -Wpedantic -D_GNU_SOURCE

OPENSSL_PREFIX ?=
ifeq ($(OPENSSL_PREFIX),)
ifneq ($(wildcard $(ROOT)/.deps/openssl-dev/usr/include/openssl/ssl.h),)
OPENSSL_PREFIX := $(ROOT)/.deps/openssl-dev/usr
endif
endif

ifneq ($(OPENSSL_PREFIX),)
OPENSSL_CPPFLAGS := -I$(OPENSSL_PREFIX)/include -I$(OPENSSL_PREFIX)/include/x86_64-linux-gnu
OPENSSL_LDFLAGS := -L$(OPENSSL_PREFIX)/lib/x86_64-linux-gnu -Wl,-rpath,$(OPENSSL_PREFIX)/lib/x86_64-linux-gnu
OPENSSL_LIBS := -lssl -lcrypto
else
OPENSSL_CPPFLAGS := $(shell pkg-config --cflags openssl 2>/dev/null)
OPENSSL_LDFLAGS :=
OPENSSL_LIBS := $(shell pkg-config --libs openssl 2>/dev/null || echo "-lssl -lcrypto")
endif

LDLIBS := $(OPENSSL_LIBS) -lpthread

.PHONY: all certs clean run-check

all: $(SERVER)

$(BUILD_DIR):
	mkdir -p $(BUILD_DIR)

$(SERVER): $(ROOT)/src/workshop_server.c | $(BUILD_DIR)
	$(CC) $(CFLAGS) $(OPENSSL_CPPFLAGS) -o $@ $< $(OPENSSL_LDFLAGS) $(LDLIBS)

certs:
	bash $(ROOT)/scripts/generate_certs.sh $(ROOT)/certs

clean:
	rm -rf $(BUILD_DIR)
