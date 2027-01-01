#!/usr/bin/env bash
# 깨끗한 컨테이너에서 launch/install.sh 와 배포 묶음 시험.
# 채굴은 하지 않는다(시험에서는 채굴하지 않는다). 묶음: dist/ 의 최신 tar.gz
#   bash tests/install_test.sh [이미지 ...]   기본: ubuntu:24.04 ubuntu:22.04 debian:12
set -uo pipefail
cd "$(dirname "$0")/.."
B=$(ls -t dist/quagentum-*-linux-x86_64.tar.gz | head -1); [ -f "$B" ] || { echo "묶음 없음: tools/release.sh 먼저"; exit 2; }
SHA=$(sha256sum "$B" | awk '{print $1}')
W=$(mktemp -d); trap 'rm -rf "$W"' EXIT
cp "$B" "$W/good.tgz"; cp launch/install.sh "$W/install.sh"
# 묶음 안의 파일 하나를 바꾸고 다시 싼 것 — 바깥 검증값은 맞지만 안쪽 목록과 어긋나야 한다
mkdir "$W/t" && tar -xzf "$B" -C "$W/t" && echo '// tampered' >> "$W"/t/quagentum-*/agent/cli.js && (cd "$W/t" && tar -czf "$W/tampered.tgz" quagentum-*) && rm -rf "$W/t"
TSHA=$(sha256sum "$W/tampered.tgz" | awk '{print $1}')
python3 -I - "$B" "$W" <<'PY'
import io, sys, tarfile, hashlib, os, tempfile, subprocess
src, w = sys.argv[1], sys.argv[2]
top = tarfile.open(src).getmembers()[0].name.split('/')[0]
def add(t, name, data=b'x', kind=tarfile.REGTYPE, link=''):
    i = tarfile.TarInfo(name); i.type = kind; i.linkname = link; i.size = len(data) if kind == tarfile.REGTYPE else 0
    t.addfile(i, io.BytesIO(data) if kind == tarfile.REGTYPE else None)
# 1) 링크가 든 묶음  2) 폴더 밖(..)으로 나가는 경로
for out, extra in (('link.tgz', lambda t: add(t, f'{top}/bin/evil', kind=tarfile.SYMTYPE, link='/etc/passwd')),
                   ('dotdot.tgz', lambda t: add(t, f'{top}/../evil.txt'))):
    with tarfile.open(src) as a, tarfile.open(f'{w}/{out}', 'w:gz') as b:
        for m in a.getmembers(): b.addfile(m, a.extractfile(m) if m.isfile() else None)
        extra(b)
# 3) 목록은 맞지만 Node 가 안 도는 새 버전 — 설치 실패 시 이전 버전이 그대로 남는지
d = tempfile.mkdtemp(); subprocess.run(['tar', '-xzf', src, '-C', d], check=True); r = f'{d}/{top}'
open(f'{r}/VERSION', 'w').write('9.9.9-broken\n'); open(f'{r}/node/bin/node', 'w').write('#!/bin/sh\nexit 1\n')
os.remove(f'{r}/MANIFEST.sha256')
subprocess.run(f"cd {r} && find . -type f ! -name MANIFEST.sha256 -print0 | sort -z | xargs -0 sha256sum > MANIFEST.sha256", shell=True, check=True)
subprocess.run(['tar', '-czf', f'{w}/broken.tgz', '-C', d, top], check=True)
for f in ('link.tgz', 'dotdot.tgz', 'broken.tgz'): print(f, hashlib.sha256(open(f'{w}/{f}', 'rb').read()).hexdigest(), file=open(f'{w}/sums', 'a'))
PY
chmod -R a+rX "$W"   # 컨테이너 안 일반 사용자가 읽을 수 있게(mktemp 는 700)

cat > "$W/inside.sh" <<'IN'
set -u; P=0; F=0
ok() { echo "PASS $1"; P=$((P+1)); }; no() { echo "FAIL $1"; F=$((F+1)); }
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq >/dev/null && apt-get install -y -qq python3 ca-certificates >/dev/null || { echo "apt 실패"; exit 3; }
useradd -m u
as() { su u -s /bin/sh -c "cd /w && $1"; }
as "test -r install.sh && test -r good.tgz" || { echo "FAIL 사용자가 /w 를 못 읽음 — 이하 결과 무효"; exit 4; }
# 루트는 거부
sh /w/install.sh --bundle /w/good.tgz --sha256 "$SHA" >/dev/null 2>&1 && no root-refused || ok root-refused
# 검증값 불일치 → 아무것도 설치 안 됨
as "sh install.sh --bundle good.tgz --sha256 $(printf '0%.0s' $(seq 64))" >/dev/null 2>&1 && no sha-mismatch || { [ ! -e /home/u/.local/share/quagentum/current ] && ok sha-mismatch || no sha-mismatch-left-files; }
# 안쪽 파일 변조 → 목록 대조에서 멈춤
as "sh install.sh --bundle tampered.tgz --sha256 $TSHA" 2>&1 | grep -q 'manifest' && [ ! -e /home/u/.local/share/quagentum/current ] && ok manifest-tamper || no manifest-tamper
# 오래된 glibc·다른 CPU 흉내 → 거부
mkdir -p /w/fake && printf '#!/bin/sh\necho glibc 2.31\n' > /w/fake/getconf && printf '#!/bin/sh\n[ "$1" = -m ] && echo aarch64 || /usr/bin/uname "$@"\n' > /w/fake/uname && chmod 755 /w/fake/*
su u -s /bin/sh -c "cd /w && mkdir -p /tmp/a && cp fake/getconf /tmp/a/ && PATH=/tmp/a:\$PATH sh install.sh --bundle good.tgz --sha256 $SHA" 2>&1 | grep -q 'glibc 2.31 is too old' && ok old-glibc || no old-glibc
su u -s /bin/sh -c "cd /w && mkdir -p /tmp/b && cp fake/uname /tmp/b/ && PATH=/tmp/b:\$PATH sh install.sh --bundle good.tgz --sha256 $SHA" 2>&1 | grep -q 'only x86_64' && ok wrong-arch || no wrong-arch
# 정상 설치
as "sh install.sh --bundle good.tgz --sha256 $SHA" > /w/out.txt 2>&1 && grep -q 'Nothing is running and nothing is mining' /w/out.txt && ok install || { no install; cat /w/out.txt; }
CA=/home/u/.local/bin/coin-agent
as "$CA --help" | grep -q 'owner-key' && ok coin-agent-help || no coin-agent-help
as "/home/u/.local/share/quagentum/current/build/bin/bitcoind -version" | grep -q 'Quagentum' && ok node-binary || no node-binary
# 주인 열쇠 만들기·허가서 서명 = 묶음 안의 quagentum-pq(ML-DSA)가 이 OS 에서 돈다는 증거
as "cd /tmp && $CA owner-key owner.key >/tmp/ok.txt 2>&1 && $CA sign-policy /home/u/.local/share/quagentum/current/agent/policy.example.json --key owner.key --out p.jws >>/tmp/ok.txt 2>&1" && [ -s /tmp/p.jws ] && ok owner-sign || { no owner-sign; cat /tmp/ok.txt; }
cat /proc/[0-9]*/cmdline 2>/dev/null | tr '\0' ' ' | grep -qE '[a]gent_miner|[b]itcoind' && no nothing-running || ok nothing-running
sm() { awk -v f="$1" '$1==f {print $2}' /w/sums; }
PFX=/home/u/.local/share/quagentum; OLD=$(readlink $PFX/current)
as "sh install.sh --bundle link.tgz --sha256 $(sm link.tgz)" 2>&1 | grep -q 'links or special' && [ "$(readlink $PFX/current)" = "$OLD" ] && ok refuse-link || no refuse-link
as "sh install.sh --bundle dotdot.tgz --sha256 $(sm dotdot.tgz)" 2>&1 | grep -q 'outside its own folder' && [ ! -e /home/u/.local/share/evil.txt ] && ok refuse-dotdot || no refuse-dotdot
as "sh install.sh --bundle broken.tgz --sha256 $(sm broken.tgz)" 2>&1 | grep -q 'Nothing was changed' && [ "$(readlink $PFX/current)" = "$OLD" ] && ! ls -d $PFX/versions/.staging-* >/dev/null 2>&1 && [ ! -e $PFX/versions/9.9.9-broken ] && ok rollback-keeps-old || no rollback-keeps-old
# 같은 버전 재설치: 지우지 않고 옆으로 옮겨 두며, current 는 새 사본을 가리킨다
as "sh install.sh --bundle good.tgz --sha256 $SHA" > /w/re.txt 2>&1 && grep -q 'previous copy' /w/re.txt && ls -d $PFX/versions/.replaced-* >/dev/null 2>&1 && [ "$(readlink $PFX/current)" = "$OLD" ] && as "$CA --help" | grep -q owner-key && ok reinstall-same-version-keeps-old || { no reinstall-same-version-keeps-old; cat /w/re.txt; }
# 같은 버전 재설치 중 전환이 실패하면(current 자리에 지울 수 없는 폴더) 옛 사본을 되돌린다
su u -s /bin/sh -c "mv $PFX/current $PFX/current.keep && mkdir -p $PFX/current/blocker && ln -s versions/$(basename $OLD) $PFX/current.new.x"
as "sh install.sh --bundle good.tgz --sha256 $SHA" 2>&1 | grep -q 'Nothing was changed' && [ -d "$PFX/$OLD" ] && [ -x "$PFX/$OLD/bin/coin-agent" ] && ! ls -d $PFX/versions/.staging-* >/dev/null 2>&1 && ok switch-failure-restores || no switch-failure-restores
su u -s /bin/sh -c "rm -rf $PFX/current $PFX/current.new.x && mv $PFX/current.keep $PFX/current"

su u -s /bin/bash -c "exec -a $PFX/current/bin/fake-wallet sleep 60" >/dev/null 2>&1 & SP=$!; sleep 1
as "sh install.sh --uninstall" 2>&1 | grep -q 'still running' && [ -d $PFX/current/ ] && ok uninstall-refused-while-running || no uninstall-refused-while-running
kill $SP 2>/dev/null; for q in /proc/[0-9]*; do case $(tr '\0' ' ' < $q/cmdline 2>/dev/null) in *fake-wallet*) kill ${q#/proc/} 2>/dev/null ;; esac; done; sleep 1
# 제거 안전: 홈 밖·홈 자체·표식 없는 폴더는 지우지 않는다, root 로는 거부
su u -s /bin/sh -c "mkdir -p /tmp/victim/keep ~/notours && echo x > ~/notours/keep"
as "QUAGENTUM_PREFIX=/tmp/victim sh install.sh --uninstall" 2>&1 | grep -q 'inside your home' && [ -f /tmp/victim/keep/../keep -o -d /tmp/victim/keep ] && ok uninstall-refuses-outside-home || no uninstall-refuses-outside-home
as "QUAGENTUM_PREFIX=/home/u sh install.sh --uninstall" 2>&1 | grep -q 'inside your home' && [ -d /home/u/.local ] && ok uninstall-refuses-home-itself || no uninstall-refuses-home-itself
as "QUAGENTUM_PREFIX=/home/u/notours sh install.sh --uninstall" 2>&1 | grep -q 'not made by this installer' && [ -f /home/u/notours/keep ] && ok uninstall-refuses-unmarked || no uninstall-refuses-unmarked
as "QUAGENTUM_PREFIX=/home/u/notours sh install.sh --bundle good.tgz --sha256 $SHA" 2>&1 | grep -q 'not made by this installer' && [ -f /home/u/notours/keep ] && [ ! -e /home/u/notours/current ] && ok install-refuses-foreign-folder || no install-refuses-foreign-folder
su u -s /bin/sh -c 'mkdir -p ~/notours/current/bin && printf "#!/bin/sh\ntouch /tmp/RAN\n" > ~/notours/current/bin/coin-agent && chmod 755 ~/notours/current/bin/coin-agent'
as "QUAGENTUM_PREFIX=/home/u/notours sh install.sh --uninstall" >/dev/null 2>&1; [ ! -e /tmp/RAN ] && ok uninstall-unmarked-runs-nothing || no uninstall-unmarked-runs-nothing
su u -s /bin/sh -c "mkdir -p /tmp/outside ~/fbin && ln -s /tmp/outside ~/linked && echo mine > ~/fbin/coin-agent"
as "QUAGENTUM_PREFIX=/home/u/linked sh install.sh --bundle good.tgz --sha256 $SHA" 2>&1 | grep -q 'symbolic link' && [ -z "$(ls -A /tmp/outside)" ] && ok refuses-prefix-symlink || no refuses-prefix-symlink
as "QUAGENTUM_PREFIX=/home/u/q2 QUAGENTUM_BINDIR=/home/u/fbin sh install.sh --bundle good.tgz --sha256 $SHA" 2>&1 | grep -q 'not from this installer' && [ "$(cat /home/u/fbin/coin-agent)" = mine ] && [ ! -e /home/u/q2/current ] && ok keeps-foreign-bindir-file || no keeps-foreign-bindir-file
su u -s /bin/sh -c "mkdir -p /tmp/elsewhere ~/q3 && : > ~/q3/.quagentum-install-dir && ln -s /tmp/elsewhere ~/q3/versions"
as "QUAGENTUM_PREFIX=/home/u/q3 QUAGENTUM_BINDIR=/home/u/b3 sh install.sh --bundle good.tgz --sha256 $SHA" 2>&1 | grep -q 'versions is a symbolic link' && [ -z "$(ls -A /tmp/elsewhere)" ] && ok refuses-linked-versions || no refuses-linked-versions
su u -s /bin/sh -c "mkdir -p /tmp/outbin && ln -s /tmp/outbin ~/lbin"
as "QUAGENTUM_PREFIX=/home/u/q4 QUAGENTUM_BINDIR=/tmp/outbin sh install.sh --bundle good.tgz --sha256 $SHA" 2>&1 | grep -q 'QUAGENTUM_BINDIR must be a folder inside your home' && as "QUAGENTUM_PREFIX=/home/u/q4 QUAGENTUM_BINDIR=/home/u/lbin sh install.sh --bundle good.tgz --sha256 $SHA" 2>&1 | grep -q 'QUAGENTUM_BINDIR must not be a symbolic link' && [ -z "$(ls -A /tmp/outbin)" ] && ok bindir-stays-in-home || no bindir-stays-in-home
HOME=/home/u sh /w/install.sh --uninstall 2>&1 | grep -q 'not root' && [ -d $PFX/current/ ] && ok uninstall-refuses-root || no uninstall-refuses-root
# 제거: 프로그램은 사라지고 지갑 폴더는 남는다
su u -s /bin/sh -c "mkdir -p ~/.coin-agent && echo keep > ~/.coin-agent/wallet-marker"
as "sh install.sh --uninstall" >/dev/null 2>&1
[ ! -e /home/u/.local/share/quagentum ] && [ ! -e $CA ] && [ -f /home/u/.coin-agent/wallet-marker ] && ok uninstall-keeps-wallet || no uninstall-keeps-wallet
echo "RESULT pass=$P fail=$F"; [ $F -eq 0 ]
IN

RC=0
for IMG in "${@:-ubuntu:24.04 ubuntu:22.04 debian:12}"; do for I in $IMG; do
  echo "=== $I"
  docker run --rm -e SHA="$SHA" -e TSHA="$TSHA" -v "$W:/w" --memory 2g --cpus 1 "$I" bash /w/inside.sh || RC=1
done; done
exit $RC
