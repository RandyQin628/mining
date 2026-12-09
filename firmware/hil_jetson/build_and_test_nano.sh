#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")"
echo "=== [1/3] Platform Info ==="
uname -a
gcc --version | head -n 1

echo "=== [2/3] Building Native aarch64 C99 Gateway Daemon & Shared Lib ==="
make clean
make all

echo "=== [3/3] Executing On-Silicon Native C99 Self-Test ==="
./xf_gw08_hil_daemon --self-test

echo ""
echo "[READY] Detected USB Serial Devices:"
ls -l /dev/ttyUSB* /dev/ttyACM* 2>/dev/null || echo "  (No /dev/ttyUSB* detected yet — plug in USB-TTL for E22-400T22D & E840-TTL)"
