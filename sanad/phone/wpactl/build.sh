#!/bin/sh
# Build wpactl for the phone (32-bit ARM, static, no libc) with the LLVM on this PC.
cd "$(dirname "$0")"
CLANG="/c/Program Files/LLVM/bin/clang.exe"
"$CLANG" --target=armv7a-linux-gnueabi -marm -O2 -ffreestanding -fno-builtin -fno-stack-protector -nostdlib -static \
  -fuse-ld=lld -Wl,-e,_start -o wpactl wpactl.c
# wlpm is 64-bit: the J6 kernel is arm64 and the driver's ioctl struct has a pointer in it (no compat translation)
"$CLANG" --target=aarch64-linux-gnu -O2 -ffreestanding -fno-builtin -fno-stack-protector -nostdlib -static \
  -fuse-ld=lld -Wl,-e,_start -o wlpm wlpm.c
