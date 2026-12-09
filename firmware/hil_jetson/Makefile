# MineShield Phase 7 — Native aarch64 C99 Makefile for NVIDIA Jetson Nano (Ubuntu 18.04 / L4T R32.5.1)
CC      ?= gcc
CFLAGS  := -std=c99 -O2 -Wall -Wextra -Werror -Wshadow -D_POSIX_C_SOURCE=200809L
LDFLAGS := -lm

CORE_SRCS := \
	../protocol/lora_frame_protocol.c \
	../xf_cm500/blast_filter_mcu.c \
	../xf_cm500/adaptive_fsm.c \
	../xf_gw08/gw_blast_correlator.c \
	../xf_gw08/gw_flash_spooler.c \
	../xf_gw08/gw_gnss_akf.c \
	../xf_gw08/gw_thermal_rls.c

DAEMON_SRCS := $(CORE_SRCS) port_jetson_posix.c xf_gw08_hil_daemon.c

.PHONY: all test clean

all: xf_gw08_hil_daemon libxf_v2_bench.so

xf_gw08_hil_daemon: $(DAEMON_SRCS) port_jetson_posix.h
	$(CC) $(CFLAGS) -o $@ $(DAEMON_SRCS) $(LDFLAGS)

libxf_v2_bench.so: $(CORE_SRCS)
	$(CC) $(CFLAGS) -fPIC -shared -o $@ $(CORE_SRCS) $(LDFLAGS)

test: xf_gw08_hil_daemon
	./xf_gw08_hil_daemon --self-test

clean:
	rm -f xf_gw08_hil_daemon libxf_v2_bench.so
