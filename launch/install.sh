#!/bin/sh
# Quagentum agent installer.
# It installs files only. It never starts mining: that needs the owner's signed policy (coin-agent setup).
#
#   sh install.sh --bundle <file-or-https-url> --sha256 <64 hex>    install
#   sh install.sh --uninstall                                         remove the program; the wallet in ~/.coin-agent stays
#
# Needs: Linux x86_64, glibc >= 2.35, Python >= 3.10, 1 GB free memory, 8 GB free disk. Node.js comes in the bundle.
set -eu

PREFIX=${QUAGENTUM_PREFIX:-$HOME/.local/share/quagentum}
BINDIR=${QUAGENTUM_BINDIR:-$HOME/.local/bin}
BUNDLE= SHA= UNINSTALL= ALLOW_ROOT=
say() { printf '%s\n' "$*"; }
die() { printf 'quagentum install: %s\n' "$*" >&2; exit 1; }

while [ $# -gt 0 ]; do
  case $1 in
    --bundle) BUNDLE=${2:?}; shift 2 ;;
    --sha256) SHA=${2:?}; shift 2 ;;
    --uninstall) UNINSTALL=1; shift ;;
    --allow-root) ALLOW_ROOT=1; shift ;;
    -h|--help) sed -n '2,9p' "$0"; exit 0 ;;
    *) die "unknown option: $1" ;;
  esac
done

# Is any program from this install still running? (a wallet or miner left running must not lose its files)
# Compare in the shell, not with grep: grep's own command line holds the path and would always match itself.
# The program folder must be a folder this script made: under your home, not the home itself, and marked.
# Uninstall deletes only such a folder, so a mistyped QUAGENTUM_PREFIX can never remove anything else.
MARK=.quagentum-install-dir
case $PREFIX in /*) ;; *) die "QUAGENTUM_PREFIX must be an absolute path." ;; esac
case $PREFIX in *'/../'*|*/..|*'/./'*|*/.) die "QUAGENTUM_PREFIX must not contain . or .. parts." ;; esac
PREFIX=${PREFIX%/}
case $PREFIX in "$HOME"/?*) ;; *) die "QUAGENTUM_PREFIX must be a folder inside your home folder ($HOME), not $PREFIX." ;; esac
# Resolve links too: a link inside home that points elsewhere is refused.
[ ! -L "$PREFIX" ] || die "QUAGENTUM_PREFIX must not be a symbolic link."
RHOME=$(cd "$HOME" && pwd -P); P0=$PREFIX; while [ ! -e "$P0" ]; do P0=$(dirname "$P0"); done
case $(cd "$P0" && pwd -P)/ in "$RHOME"/*) ;; *) die "QUAGENTUM_PREFIX resolves outside your home folder." ;; esac
# The command folder gets the same limits: absolute, inside home after resolving links, not a link itself.
case $BINDIR in /*) ;; *) die "QUAGENTUM_BINDIR must be an absolute path." ;; esac
case $BINDIR in *'/../'*|*/..|*'/./'*|*/.) die "QUAGENTUM_BINDIR must not contain . or .. parts." ;; esac
BINDIR=${BINDIR%/}
case $BINDIR in "$HOME"/?*) ;; *) die "QUAGENTUM_BINDIR must be a folder inside your home folder ($HOME)." ;; esac
[ ! -L "$BINDIR" ] || die "QUAGENTUM_BINDIR must not be a symbolic link."
B0=$BINDIR; while [ ! -e "$B0" ]; do B0=$(dirname "$B0"); done
case $(cd "$B0" && pwd -P)/ in "$RHOME"/*) ;; *) die "QUAGENTUM_BINDIR resolves outside your home folder." ;; esac
# coin-agent in BINDIR must be ours (a link to this install) or absent; never replace someone else's file.
LINK=$BINDIR/coin-agent
ours_link() { [ -L "$LINK" ] && [ "$(readlink "$LINK")" = "$PREFIX/current/bin/coin-agent" ]; }
[ "$(id -u)" != 0 ] || [ -n "$ALLOW_ROOT" ] || die "run this as your normal user, not root. Use --allow-root only inside a throwaway container."
running() { for c in /proc/[0-9]*/cmdline; do x=$(tr '\0' ' ' < "$c" 2>/dev/null) || continue; case $x in *"$PREFIX/"*) return 0 ;; esac; done; return 1; }

if [ -n "$UNINSTALL" ]; then
  [ -d "$PREFIX" ] || die "nothing is installed in $PREFIX."
  [ -f "$PREFIX/$MARK" ] || die "$PREFIX was not made by this installer (no $MARK marker); nothing was run or deleted."
  if [ -x "$PREFIX/current/bin/coin-agent" ]; then
    "$PREFIX/current/bin/coin-agent" uninstall || die "coin-agent could not remove its service; nothing was deleted. Run: coin-agent uninstall, then try again."
  fi
  running && die "a Quagentum program is still running from $PREFIX (stop it with: coin-agent mining stop, or stop the agent you started by hand); nothing was deleted."
  if ours_link; then rm -f "$LINK"; fi
  rm -rf "$PREFIX"
  [ ! -e "$PREFIX" ] || die "could not delete $PREFIX completely."
  say "Removed the program from $PREFIX."
  [ -d "$HOME/.coin-agent" ] && say "The wallet and keys are still in $HOME/.coin-agent. Delete that folder yourself only if you are sure it holds no coins."
  exit 0
fi

# 1) Is this computer suitable? Refuse early with the reason, before downloading anything.
[ "$(id -u)" != 0 ] || [ -n "$ALLOW_ROOT" ] || die "run this as your normal user, not root (the agent runs as a user service). Use --allow-root only inside a throwaway container."
[ "$(uname -s)" = Linux ] || die "only Linux is supported for now (found $(uname -s))."
[ "$(uname -m)" = x86_64 ] || die "only x86_64 is supported for now (found $(uname -m))."
G=$(getconf GNU_LIBC_VERSION 2>/dev/null | awk '{print $2}')
[ -n "$G" ] || die "glibc not found (Alpine/musl is not supported)."
[ "$(printf '%s\n2.35\n' "$G" | sort -V | head -1)" = 2.35 ] || die "glibc $G is too old; 2.35 or newer is needed (Ubuntu 22.04+, Debian 12+)."
command -v python3 >/dev/null || die "python3 is needed for the miner. Install it with your package manager."
python3 -c 'import sys; sys.exit(sys.version_info < (3, 10))' || die "Python 3.10 or newer is needed (found $(python3 -V 2>&1))."
MEM=$(awk '/MemAvailable/ {print int($2/1024)}' /proc/meminfo)
[ "$MEM" -ge 1024 ] || die "only ${MEM} MB of memory is free; at least 1024 MB is needed (miner light mode about 300 MB, plus the node)."
if [ -e "$PREFIX" ] && [ ! -f "$PREFIX/$MARK" ]; then
  [ -z "$(ls -A "$PREFIX" 2>/dev/null)" ] || die "$PREFIX already exists and was not made by this installer; choose another QUAGENTUM_PREFIX."
fi
mkdir -p "$PREFIX" "$BINDIR"
{ [ ! -e "$LINK" ] && [ ! -L "$LINK" ]; } || ours_link || die "$LINK already exists and is not from this installer; move it away or set QUAGENTUM_BINDIR."
DISK=$(df -Pk "$PREFIX" | awk 'NR==2 {print int($4/1048576)}')
[ "$DISK" -ge 8 ] || die "only ${DISK} GB of disk is free under $PREFIX; at least 8 GB is needed."

# 2) Fetch the bundle and compare it with the checksum published next to the command. Any mismatch stops here.
[ -n "$BUNDLE" ] || die "--bundle is required (the published command includes it)."
printf '%s' "$SHA" | grep -Eq '^[0-9a-f]{64}$' || die "--sha256 must be the 64-character checksum published with the command."
TMP=$(mktemp -d); trap 'rm -rf "$TMP"' EXIT
case $BUNDLE in
  https://*) if command -v curl >/dev/null; then curl -fsSL --proto '=https' --proto-redir '=https' -o "$TMP/b.tgz" "$BUNDLE"; elif command -v wget >/dev/null; then wget -q --https-only -O "$TMP/b.tgz" "$BUNDLE"; else die "curl or wget is needed to download."; fi ;;
  http://*) die "refusing a plain http:// download." ;;
  *) [ -f "$BUNDLE" ] || die "no such file: $BUNDLE"; cp "$BUNDLE" "$TMP/b.tgz" ;;
esac
GOT=$(sha256sum "$TMP/b.tgz" | awk '{print $1}')
[ "$GOT" = "$SHA" ] || die "checksum mismatch: expected $SHA, got $GOT. Nothing was installed."

# 3) Look inside before unpacking: one top folder, only plain files and folders, no absolute or ".." paths, no links.
tar -tvzf "$TMP/b.tgz" > "$TMP/list" || die "the bundle is not a readable tar.gz."
awk '{t=substr($1,1,1); if (t!="-" && t!="d") {print "type " t ": " $NF; bad=1}} END {exit bad}' "$TMP/list" >&2 || die "the bundle contains links or special files. Nothing was installed."
tar -tzf "$TMP/b.tgz" | awk -F/ 'NR==1 {top=$1} $1!=top || /^\// || /(^|\/)\.\.(\/|$)/ {print; bad=1} END {exit bad || top !~ /^quagentum-[0-9A-Za-z._-]+-linux-x86_64$/}' >&2 || die "the bundle has paths outside its own folder. Nothing was installed."
mkdir -p "$TMP/x" && tar -xzf "$TMP/b.tgz" -C "$TMP/x" --no-same-owner --no-same-permissions
set -- "$TMP"/x/quagentum-*; [ $# -eq 1 ] && [ -f "$1/VERSION" ] || die "the bundle does not look like a Quagentum bundle."
VER=$(cat "$1/VERSION"); printf '%s' "$VER" | grep -Eq '^[0-9A-Za-z._-]+$' || die "the bundle has an invalid version name."
(cd "$1" && sha256sum -c --quiet MANIFEST.sha256) || die "a file inside the bundle does not match its manifest. Nothing was installed."

# 4) Prove the pieces run here, from a staging folder, before anything already installed is touched.
: > "$PREFIX/$MARK"   # marked only now, after every check on the bundle passed
mkdir -p "$PREFIX/versions"
# Inside the install folder, the parts we move and replace must be real folders/links we made, not links elsewhere.
[ ! -L "$PREFIX/versions" ] || die "$PREFIX/versions is a symbolic link; refusing."
if [ -L "$PREFIX/current" ]; then case $(readlink "$PREFIX/current") in versions/*/*|*..*) die "$PREFIX/current points outside $PREFIX/versions; refusing." ;; versions/?*) ;; *) die "$PREFIX/current points outside $PREFIX/versions; refusing." ;; esac; fi
if [ -e "$PREFIX/current.new" ] || [ -L "$PREFIX/current.new" ]; then [ -L "$PREFIX/current.new" ] && rm -f "$PREFIX/current.new" || die "$PREFIX/current.new is in the way and is not a link; refusing."; fi
NEW=$PREFIX/versions/.staging-$$; rm -rf "$NEW"; mv "$1" "$NEW"
fail() { rm -rf "$NEW"; die "$1 Nothing was changed."; }
"$NEW/node/bin/node" -e 'process.exit(0)' || fail "the bundled Node.js does not run on this computer."
"$NEW/build/bin/bitcoind" -version >/dev/null || fail "the node program does not run on this computer."
"$NEW/bin/coin-agent" --help >/dev/null || fail "coin-agent does not run on this computer."
python3 -c "import ctypes, sys; ctypes.CDLL(sys.argv[1])" "$NEW/lib/libwork.so" || fail "the miner library does not load on this computer."

# 5) Switch over. A version that is running is never overwritten; the previous version stays for rollback.
#    Nothing old is deleted here: a folder with the same version is moved aside (a running program keeps its open files
#    after a rename) and put back if the switch fails. Old folders are removed only by --uninstall.
running && fail "a Quagentum program is running from $PREFIX; stop it first (coin-agent mining stop)."
OLDV=""
if [ -e "$PREFIX/versions/$VER" ]; then OLDV=$PREFIX/versions/.replaced-$VER-$(date +%s)-$$; mv "$PREFIX/versions/$VER" "$OLDV" || fail "could not move the old $VER aside."; fi
PREV=""; [ -L "$PREFIX/current" ] && PREV=$(readlink "$PREFIX/current")
# Undo every step that happened, best effort, then always report. No step here may end the script early.
# Every step that fails is named; "Nothing was changed" is said only when the earlier state is verified back.
undo() {
  U=""
  rm -f "$PREFIX/current.new" || U="$U current.new"
  if [ -d "$PREFIX/versions/$VER" ] && [ ! -e "$NEW" ]; then mv "$PREFIX/versions/$VER" "$NEW" || U="$U versions/$VER"; fi
  if [ -n "$OLDV" ] && [ ! -e "$PREFIX/versions/$VER" ]; then mv "$OLDV" "$PREFIX/versions/$VER" || U="$U $OLDV"; fi
  if [ -n "$PREV" ]; then { ln -sfn "$PREV" "$PREFIX/current.new" && mv -T "$PREFIX/current.new" "$PREFIX/current"; } || U="$U current"
  elif [ -L "$PREFIX/current" ]; then rm -f "$PREFIX/current" || U="$U current"; fi
  # verify the result, not only the exit codes
  if [ -n "$PREV" ] && [ "$(readlink "$PREFIX/current" 2>/dev/null)" != "$PREV" ]; then U="$U current"; fi
  if [ -n "$OLDV" ] && [ -e "$OLDV" ]; then U="$U $OLDV"; fi
  rm -rf "$NEW" || U="$U $NEW"
  [ -z "$U" ] || die "$1 Restoring the earlier install also failed for:$U. Check $PREFIX by hand; $PREFIX/current should point to ${PREV:-nothing}."
  fail "$1"; }
mv "$NEW" "$PREFIX/versions/$VER" || undo "could not place version $VER."
{ ln -sfn "versions/$VER" "$PREFIX/current.new" && mv -T "$PREFIX/current.new" "$PREFIX/current"; } || undo "could not switch to version $VER."
{ ours_link || ln -s "$PREFIX/current/bin/coin-agent" "$LINK"; } || undo "could not link $BINDIR/coin-agent."
[ -n "$OLDV" ] && say "The previous copy of $VER was kept in $OLDV (removed with --uninstall)."

say "Installed Quagentum agent $VER in $PREFIX (command: $BINDIR/coin-agent)."
say "Nothing is running and nothing is mining. Next, the owner does this once on a computer they control:"
say "  coin-agent owner-key owner.key"
say "  coin-agent sign-policy policy.json --key owner.key --out policy.jws   (example: $PREFIX/current/agent/policy.example.json)"
say "Then on this computer: coin-agent setup --owner <owner id> --policy policy.jws ..."
say "Stop mining any time: coin-agent mining stop. Remove: sh install.sh --uninstall"
case ":$PATH:" in *":$BINDIR:"*) ;; *) say "Note: $BINDIR is not on your PATH." ;; esac
