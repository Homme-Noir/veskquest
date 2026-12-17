#!/usr/bin/env sh
# Build the hook stub for Linux (gcc) and Windows (mingw-w64 cross compiler or MSVC-free gcc).
# Output goes to veskquest/stub/, which is packaged with veskquest.
set -eu
cd "$(dirname "$0")"
OUT=../veskquest/stub
mkdir -p "$OUT"
CFLAGS="-O2 -Wall -Wextra -Werror -s"
if command -v gcc >/dev/null && [ "$(uname -s)" = Linux ]; then
    gcc $CFLAGS -static -o "$OUT/vq-stub-linux-$(uname -m)" vq_stub.c
fi
for cc in x86_64-w64-mingw32-gcc gcc; do
    if command -v "$cc" >/dev/null && { [ "$cc" != gcc ] || [ "${OS:-}" = Windows_NT ]; }; then
        "$cc" $CFLAGS -mwindows -o "$OUT/vq-stub-windows-x86_64.exe" vq_stub.c
        break
    fi
done
ls -la "$OUT"
