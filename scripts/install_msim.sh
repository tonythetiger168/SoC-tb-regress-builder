#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Install minisim (msim and its tools) from a release of
# github.com/tonythetiger168/minisim, and uvm-core like install_tools.sh.
# Env: MSIM_VERSION (default 0.1.1), MSIM_PREFIX (default /opt/minisim)
set -euo pipefail
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
VER="${MSIM_VERSION:-0.1.1}"
PREFIX="${MSIM_PREFIX:-/opt/minisim}"
UVM_TAG="${UVM_CORE_TAG:-2020.3.1}"
SUDO=""; [ "$(id -u)" -eq 0 ] || SUDO="sudo"

if [ ! -x "$PREFIX/bin/msim" ] || ! "$PREFIX/bin/msim" -version | grep -q "msim $VER "; then
  # runtime libraries of the release build (libffi for DPI, OpenSSL for 1735)
  $SUDO apt-get install -y -qq libffi8 libssl3 zlib1g g++ >/dev/null 2>&1 || true
  tmp="$(mktemp -d)"
  url="https://github.com/tonythetiger168/minisim/releases/download/v${VER}/minisim-${VER}-Linux.tar.gz"
  if command -v gh >/dev/null && [ -n "${GH_TOKEN:-}" ]; then
    gh release download "v${VER}" -R tonythetiger168/minisim -p "minisim-${VER}-Linux.tar.gz" -D "$tmp"
  else
    curl -fsSL "$url" -o "$tmp/minisim-${VER}-Linux.tar.gz"
  fi
  $SUDO mkdir -p "$PREFIX"
  $SUDO tar xzf "$tmp/minisim-${VER}-Linux.tar.gz" -C "$PREFIX" --strip-components=1
  rm -rf "$tmp"
fi
"$PREFIX/bin/msim" -version | head -1

if [ ! -f "$REPO/uvm-core/src/uvm_pkg.sv" ]; then
  git clone -q --depth 1 --branch "$UVM_TAG" https://github.com/accellera-official/uvm-core.git "$REPO/uvm-core"
fi
echo "export PATH=$PREFIX/bin:\$PATH"
