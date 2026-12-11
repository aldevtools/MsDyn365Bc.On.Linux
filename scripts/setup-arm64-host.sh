#!/usr/bin/env bash
# Prepare an arm64 (aarch64) Linux host to run this stack under FEX-Emu.
# Experimental: see docs/ARM64-LESSONS.md for what it took and what still fails.
#
#   scripts/setup-arm64-host.sh --check   # report only, change nothing
#   scripts/setup-arm64-host.sh           # install what is missing, ask first
#   scripts/setup-arm64-host.sh --yes     # same, unattended
#
# What it installs, only where missing:
#   1. docker + compose v2 + buildx        (Ubuntu's docker.io by default;
#                                           --docker-ce for Docker's own repo)
#   2. FEX-Emu from ppa:fex-emu/fex        (microarch build chosen from
#                                           /proc/cpuinfo; version pinned to
#                                           FEX_VERSION below and held)
#   3. the FEX-x86_64 binfmt_misc handler  (so `platform: linux/amd64`
#                                           containers run without extra flags)
#   4. optionally the arm64 .NET 8 SDK     (--with-dotnet; only needed to hack
#                                           on StartupHook natively)
#
# Then it VERIFIES, rather than assuming:
#   - FEX runs a static x86-64 binary on the host
#   - FEX runs an x86-64 binary INSIDE an amd64 container with the mounts from
#     docker-compose.arm64.yml
#
# Measured on Ubuntu 26.04 / Qualcomm Oryon / FEX 2608 armv8.4: BC 28.4 with all
# 137 apps and the web client, "Ready for extensions" in 127 s, using
# docker-compose.arm64-goal.yml. SQL Server under emulation is the weak point:
# it aborts every few hours, which is what scripts/arm64-backup.sh and
# scripts/arm64-recover.sh are for.
#
# What it will never do: remove anything, restart the docker daemon without
# asking, or touch BC_* configuration.
set -uo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.." || exit 1

CHECK_ONLY=0; ASSUME_YES=0; DOCKER_CE=0; WITH_DOTNET=0
FEX_PPA="ppa:fex-emu/fex"
# The FEX release to install. Keep it equal to FEX_VERSION in
# src/Dockerfile.fex-graft (the arm64 lint workflow checks this). The PPA keeps
# only its newest build, so when it moves on, the install below fails and says
# so; raise both values together in a reviewed change.
FEX_VERSION=2612.1
OVERLAY="docker-compose.arm64.yml"

while [ $# -gt 0 ]; do
  case "$1" in
    --check) CHECK_ONLY=1; shift ;;
    --yes|-y) ASSUME_YES=1; shift ;;
    --docker-ce) DOCKER_CE=1; shift ;;
    --with-dotnet) WITH_DOTNET=1; shift ;;
    -h|--help) sed -n '2,31p' "$0" | sed 's/^# \?//'; exit 0 ;;
    *) echo "unknown argument: $1" >&2; exit 2 ;;
  esac
done

ok()   { printf '  \033[32mok\033[0m    %s\n' "$*"; }
todo() { printf '  \033[33mTODO\033[0m  %s\n' "$*"; }
bad()  { printf '  \033[31mFAIL\033[0m  %s\n' "$*"; }
warn() { printf '  \033[33mwarn\033[0m  %s\n' "$*"; }
ask() {
  [ "$ASSUME_YES" = 1 ] && return 0
  [ "$CHECK_ONLY" = 1 ] && return 1
  read -r -p "  -> $1 [y/N] " a </dev/tty
  [ "$a" = y ] || [ "$a" = Y ]
}

NEED=0
echo "checking arm64 host prerequisites"

# ── 0. is this machine even a candidate ───────────────────────────────────────
ARCH=$(uname -m)
if [ "$ARCH" != "aarch64" ] && [ "$ARCH" != "arm64" ]; then
  bad "this host is $ARCH, not aarch64 — you do not need any of this"
  exit 1
fi
ok "aarch64 host"

# FEX emulates x86-64, which assumes 4 KB pages. A 16 KB-page kernel (some
# distro arm64 kernels, Asahi) is a different problem entirely, so say so up
# front rather than letting it fail three steps later.
PAGESIZE=$(getconf PAGESIZE)
if [ "$PAGESIZE" = 4096 ]; then
  ok "4 KB page size"
else
  bad "page size is $PAGESIZE — x86-64 emulation expects 4096. Stop here."
  NEED=1
fi

MEM_GB=$(awk '/MemTotal/ {printf "%d", $2/1048576}' /proc/meminfo)
if [ "$MEM_GB" -ge 12 ]; then
  ok "${MEM_GB} GB RAM"
else
  warn "${MEM_GB} GB RAM — BC + SQL wants ~15 GB; expect trouble under emulation"
fi

# ── 1. FEX microarch build ────────────────────────────────────────────────────
# The PPA ships three builds. The higher ones use newer atomics, which is
# exactly where x86 store-ordering emulation spends its time, so picking the
# right one is a real performance decision and not cosmetic.
CPUFLAGS=$(grep -m1 '^Features' /proc/cpuinfo | cut -d: -f2)
FEX_PKG=fex-emu-armv8.0
case "$CPUFLAGS" in
  *uscat*) FEX_PKG=fex-emu-armv8.4 ;;   # FEAT_LSE2
  *atomics*) FEX_PKG=fex-emu-armv8.2 ;; # FEAT_LSE
esac
ok "FEX build for this CPU: $FEX_PKG"
case "$CPUFLAGS" in
  *uscat*) : ;;
  *) warn "no FEAT_LSE2 (uscat) — TSO emulation will cost more here" ;;
esac

# ── 2. docker + compose v2 ────────────────────────────────────────────────────
install_docker() {
  if [ "$DOCKER_CE" = 1 ]; then
    # Docker's own repo. Only reached on request: it needs a keyring and a
    # codename that Docker has actually published.
    CODENAME=$(. /etc/os-release; echo "${UBUNTU_CODENAME:-$VERSION_CODENAME}")
    if ! curl -fsI "https://download.docker.com/linux/ubuntu/dists/$CODENAME/Release" >/dev/null 2>&1; then
      bad "Docker has no repo for '$CODENAME' — drop --docker-ce to use Ubuntu's docker.io"
      return 1
    fi
    sudo install -m 0755 -d /etc/apt/keyrings || return 1
    curl -fsSL https://download.docker.com/linux/ubuntu/gpg \
      | sudo gpg --dearmor --yes -o /etc/apt/keyrings/docker.gpg || return 1
    sudo chmod a+r /etc/apt/keyrings/docker.gpg
    echo "deb [arch=arm64 signed-by=/etc/apt/keyrings/docker.gpg] https://download.docker.com/linux/ubuntu $CODENAME stable" \
      | sudo tee /etc/apt/sources.list.d/docker.list >/dev/null
    sudo apt-get update -qq
    sudo apt-get install -y -qq docker-ce docker-ce-cli containerd.io \
      docker-buildx-plugin docker-compose-plugin
  else
    # Ubuntu's packages. Fewer moving parts, and adequate for a PoC.
    sudo apt-get update -qq
    sudo apt-get install -y -qq docker.io docker-compose-v2 docker-buildx
  fi
}

DOCKER_FRESH=0
if ! command -v docker >/dev/null; then
  todo "docker is not installed"
  if ask "install docker + compose v2?"; then
    install_docker && DOCKER_FRESH=1 || { bad "docker install failed"; NEED=1; }
  else
    NEED=1
  fi
else
  ok "docker present ($(docker --version 2>/dev/null | head -1))"
fi

if command -v docker >/dev/null; then
  if docker compose version >/dev/null 2>&1; then
    ok "compose v2 present ($(docker compose version --short 2>/dev/null))"
  else
    # The repo uses `docker compose up --wait`, which podman-compose and the
    # old docker-compose v1 do not support.
    todo "compose v2 plugin missing (this repo needs 'docker compose ... --wait')"
    if ask "install the compose v2 plugin?"; then
      if [ "$DOCKER_CE" = 1 ]; then sudo apt-get install -y -qq docker-compose-plugin
      else sudo apt-get install -y -qq docker-compose-v2; fi
    else NEED=1; fi
  fi

  if docker info >/dev/null 2>&1; then
    ok "docker reachable as $(id -un)"
  elif id -nG "$(id -un)" | tr ' ' '\n' | grep -qx docker; then
    warn "you are in the 'docker' group but this shell predates it — run 'newgrp docker' or re-login"
  else
    todo "cannot talk to the docker daemon as $(id -un)"
    if ask "add $(id -un) to the 'docker' group?"; then
      sudo usermod -aG docker "$(id -un)" \
        && warn "group added — run 'newgrp docker' or log out and back in, then re-run this script"
    else NEED=1; fi
  fi
fi

# ── 3. FEX-Emu ────────────────────────────────────────────────────────────────
# Versions in the PPA look like 2612.1-1~n (upstream release, packaging
# revision, Ubuntu series), so the pin matches the upstream part only.
if command -v FEX >/dev/null; then
  INSTALLED=$(dpkg-query -W -f '${Version}' "$FEX_PKG" 2>/dev/null || true)
  case "$INSTALLED" in
    "$FEX_VERSION"-*) ok "FEX $INSTALLED present ($(command -v FEX))" ;;
    *) warn "FEX present, but $FEX_PKG is '${INSTALLED:-not a PPA package}', not the tested $FEX_VERSION" ;;
  esac
else
  todo "FEX-Emu is not installed"
  if ask "add $FEX_PPA and install $FEX_PKG + fex-emu-binfmt64 $FEX_VERSION (and hold them)?"; then
    command -v add-apt-repository >/dev/null || sudo apt-get install -y -qq software-properties-common
    if sudo add-apt-repository -y "$FEX_PPA"; then
      # apt fails when the pinned version is gone, instead of installing another.
      if sudo apt-get install -y -qq "$FEX_PKG=$FEX_VERSION-*" "fex-emu-binfmt64=$FEX_VERSION-*"; then
        # Held so a later `apt upgrade` does not change the emulator under SQL
        # Server without anyone deciding to. Undo: sudo apt-mark unhold <pkgs>
        sudo apt-mark hold "$FEX_PKG" fex-emu-binfmt64 >/dev/null \
          && ok "FEX $FEX_VERSION installed and held (undo: sudo apt-mark unhold $FEX_PKG fex-emu-binfmt64)"
      else
        bad "could not install FEX $FEX_VERSION. The PPA keeps only its newest build; if"
        bad "  $FEX_VERSION is gone, FEX_VERSION here and in src/Dockerfile.fex-graft needs raising."
        NEED=1
      fi
    else
      bad "could not add $FEX_PPA"; NEED=1
    fi
  else
    NEED=1
  fi
fi

# binfmt_misc: the deb ships /usr/lib/binfmt.d/FEX-x86_64.conf, so systemd-binfmt
# owns the registration. It is not always applied at install time.
if [ -e /proc/sys/fs/binfmt_misc/FEX-x86_64 ]; then
  ok "binfmt handler FEX-x86_64 registered"
elif command -v FEX >/dev/null; then
  todo "FEX-x86_64 binfmt handler is not registered"
  if ask "register it (systemctl restart systemd-binfmt)?"; then
    sudo systemctl enable --now systemd-binfmt 2>/dev/null
    sudo systemctl restart systemd-binfmt 2>/dev/null
    if [ ! -e /proc/sys/fs/binfmt_misc/FEX-x86_64 ]; then
      # binfmt-support is the other possible owner on Debian-derived systems.
      sudo update-binfmts --enable FEX-x86_64 2>/dev/null
    fi
    [ -e /proc/sys/fs/binfmt_misc/FEX-x86_64 ] \
      && ok "binfmt handler registered" \
      || { bad "could not register the FEX-x86_64 handler"; NEED=1; }
  else
    NEED=1
  fi
fi

# Warn about a competing handler: whichever binfmt entry matches first wins, and
# it is not per-container. If qemu is also registered, which emulator you get is
# not obvious from anything in this repo.
if [ -e /proc/sys/fs/binfmt_misc/qemu-x86_64 ] && [ -e /proc/sys/fs/binfmt_misc/FEX-x86_64 ]; then
  warn "both FEX-x86_64 and qemu-x86_64 handlers are registered — the kernel picks one"
  warn "  disable the other with: echo -1 | sudo tee /proc/sys/fs/binfmt_misc/qemu-x86_64"
fi

# ── 4. the files docker-compose.arm64.yml mounts into the amd64 containers ───
# /usr/bin/FEX is dynamically linked, and binfmt's F flag pins only the
# interpreter executable, not its libraries. An amd64 container has no aarch64
# loader and no aarch64 libc, so the overlay mounts them in. A missing source
# path makes docker create an empty directory there, and FEX then fails with
# nothing pointing at the mount, so check them here.
MISSING=0
for f in $(grep -oE '^\s+- /[^:]+:' "$OVERLAY" | sed 's/^ *- //; s/:$//' | sort -u); do
  [ -e "$f" ] || { bad "$f is missing (mounted by $OVERLAY)"; MISSING=1; }
done
if [ "$MISSING" = 0 ]; then
  ok "every file $OVERLAY mounts exists on this host"
else
  [ -e /lib64/ld-linux-aarch64.so.1 ] && warn "  this distro has the loader at /lib64/ld-linux-aarch64.so.1: change both loader lines in $OVERLAY"
  NEED=1
fi

# ── 5. optional: arm64 .NET SDK, for working on StartupHook natively ─────────
if [ "$WITH_DOTNET" = 1 ]; then
  if command -v dotnet >/dev/null; then
    ok "dotnet present ($(dotnet --version 2>/dev/null))"
  elif ask "install the arm64 .NET 8 SDK to ~/.dotnet (no root)?"; then
    DND=$(mktemp -d)
    curl -fsSL https://dot.net/v1/dotnet-install.sh -o "$DND/dotnet-install.sh" \
      && bash "$DND/dotnet-install.sh" --channel 8.0 --install-dir "$HOME/.dotnet" \
      && ok "installed to ~/.dotnet — add it to PATH: export PATH=\"\$HOME/.dotnet:\$PATH\"" \
      || bad "dotnet install failed"
    rm -rf "$DND"
  fi
fi

# ── 6. verify, rather than assume ────────────────────────────────────────────
echo
echo "verifying"

# 6a. FEX on the host, with a static x86-64 binary so no guest rootfs is needed.
if command -v FEX >/dev/null; then
  # The basename MUST stay "busybox": busybox dispatches on argv[0] and exits
  # 127 with "applet not found" under any other name, which looks exactly like
  # an emulation failure and is not one.
  #
  # Fetched over https and checked against a pinned sha256 before it runs, in a
  # fresh private directory that is removed afterwards. The deb is the Ubuntu
  # 24.04 release build, which stays in the archive for that release's lifetime.
  BB_URL="https://archive.ubuntu.com/ubuntu/pool/main/b/busybox/busybox-static_1.36.1-6ubuntu3_amd64.deb"
  BB_SHA256=9936a597976a42088f977bfb204b84f02615feb42bb732ff1fdb8bef5b5c13f4
  BBD=$(mktemp -d)
  trap 'rm -rf "$BBD"' EXIT
  BBX="$BBD/busybox"
  if curl -fsSL --max-time 120 "$BB_URL" -o "$BBD/bb.deb" 2>/dev/null; then
    if printf '%s  %s\n' "$BB_SHA256" "$BBD/bb.deb" | sha256sum -c --quiet 2>/dev/null; then
      (cd "$BBD" && ar x bb.deb && tar xf data.tar.* ./usr/bin/busybox 2>/dev/null) \
        && install -m 0755 "$BBD/usr/bin/busybox" "$BBX"
    else
      bad "the x86-64 test binary did not match its pinned sha256 — not running it"
      NEED=1
    fi
  fi
  if [ -x "$BBX" ]; then
    if "$BBX" echo fex-ok 2>/dev/null | grep -qx fex-ok; then
      # Ran with no explicit interpreter → binfmt_misc dispatched it.
      ok "x86-64 binary runs via binfmt (transparent emulation works)"
    elif FEX "$BBX" echo fex-ok 2>/dev/null | grep -qx fex-ok; then
      warn "FEX works when invoked directly, but binfmt did not dispatch it"
      NEED=1
    else
      bad "FEX could not run a static x86-64 binary"
      NEED=1
    fi
  else
    warn "could not fetch the x86-64 test binary — skipped the host emulation check"
  fi
fi

# 6b. The check that actually matters: FEX inside an amd64 container.
if command -v docker >/dev/null && docker info >/dev/null 2>&1 && [ -f "$OVERLAY" ]; then
  MOUNTS=()
  while read -r m; do [ -n "$m" ] && MOUNTS+=(-v "$m"); done <<EOF
$(grep -oE '^\s+- [^ ]+:[^ ]+:ro' "$OVERLAY" | sed 's/^ *- //' | sort -u)
EOF
  if [ "${#MOUNTS[@]}" -gt 0 ]; then
    # As uid 10001 with HOME set, i.e. the way the sql container actually runs.
    # Testing this as root passes even when the real thing cannot start.
    if docker run --rm --platform linux/amd64 -e FEX_ROOTFS=/ -e HOME=/tmp \
         --user 10001:10001 "${MOUNTS[@]}" \
         debian:12-slim /bin/echo container-fex-ok 2>/dev/null | grep -q container-fex-ok; then
      ok "x86-64 container runs under FEX as non-root with the overlay mounts"
    else
      bad "could not run an amd64 container under FEX — the overlay mounts are not sufficient here"
      echo "        reproduce it directly:"
      echo "          docker run --rm --platform linux/amd64 -e FEX_ROOTFS=/ \\"
      echo "            \$(grep -oE '^\\s+- [^ ]+:ro' $OVERLAY | sed 's/^ *- /-v /' | sort -u | tr '\\n' ' ') \\"
      echo "            debian:12-slim /bin/echo hello"
      NEED=1
    fi
  fi
else
  todo "skipped the container check (needs docker access and $OVERLAY)"
fi

# ── what to do next ──────────────────────────────────────────────────────────
echo
if [ "$NEED" = 0 ]; then
  echo "host is ready."
else
  echo "host is NOT fully ready — see the FAIL/TODO lines above."
fi
[ "$DOCKER_FRESH" = 1 ] && echo "NOTE: docker was just installed; you may need 'newgrp docker' before it works as $(id -un)."
cat <<'NEXT'

next steps:

  export COMPOSE_FILE=docker-compose.yml:docker-compose.arm64.yml:docker-compose.arm64-disk.yml:docker-compose.arm64-goal.yml

  # 1. Start. SQL fails roughly 1 start in 3 under emulation (exit 134/248 or a
  #    hang). If `up` reports sql exited, run it again: before BC has restored
  #    the database there is nothing to lose.
  docker compose up -d --wait

  # 2. While you work: periodic backups, so a later SQL abort costs minutes.
  nohup bash scripts/arm64-backup.sh --interval 300 --keep 6 >/tmp/arm64-backup.log 2>&1 &

  # 3. If SQL dies later: recreate it and restore the newest backup.
  bash scripts/arm64-recover.sh

  # 4. Tear down (also removes the artifact cache and backup volumes)
  docker compose down -v

SQL is pinned to CPUs 0-3; on a host with fewer, add BC_SQL_CPUSET=0-1 (say) to
.env, so every later compose call and arm64-recover.sh sees it.
NEXT
