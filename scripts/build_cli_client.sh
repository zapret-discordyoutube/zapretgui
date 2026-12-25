#!/bin/sh
# Builds exe\zapret-cli.exe (tools/zapret_cli) in CT 201 with the same cross-compiler as winws2.
# Usage: scripts/build_cli_client.sh [output file]; default: private_zapretgui/dist/exe/zapret-cli.exe
set -eu
here="$(cd "$(dirname "$0")/.." && pwd)"
tools="${LLVM_MINGW:-/root/tools/llvm-mingw}/bin"
out="${1:-$here/../private_zapretgui/dist/exe/zapret-cli.exe}"
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT
"$tools/x86_64-w64-mingw32-windres" "$here/tools/zapret_cli/zapret_cli.rc" -O coff -o "$work/version.o"
# --no-insert-timestamp: the same source gives the same file
"$tools/x86_64-w64-mingw32-clang" -std=c11 -O2 -s -municode -Wall -Wextra -Werror -static -Wl,--no-insert-timestamp \
  "$here/tools/zapret_cli/zapret_cli.c" "$work/version.o" -o "$out"
ls -l "$out"
