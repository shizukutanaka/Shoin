#!/bin/sh
# Build the optional Rust accelerator and place it inside the shoin package
# as shoin/_shoin_accel.so (git-ignored; the package works without it).
# Usage: rust/shoin-accel/build.sh
set -eu
cd "$(dirname "$0")"
case "$(uname -s)" in
  Darwin)
    export RUSTFLAGS="${RUSTFLAGS:+$RUSTFLAGS }-C link-arg=-undefined -C link-arg=dynamic_lookup"
    library=lib_shoin_accel.dylib
    ;;
  *) library=lib_shoin_accel.so ;;
esac
cargo build --release
cp "target/release/$library" ../../shoin/_shoin_accel.so
echo "installed: shoin/_shoin_accel.so"
