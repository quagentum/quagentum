"""채굴해도 되는 기계인지, 지금 해도 되는지 판단한다. 읽기만 한다.

root 를 바꾸면 가짜 /sys, /proc 로 시험할 수 있다. 값을 읽지 못하면 «모름»이며 통과로 치지 않고 따로 알린다.
"""
import pathlib, sys, time

# Windows 에는 /sys·/proc 가 없다. 같은 값을 Windows API 로 읽는다(관리자 권한 불필요). root 를 주면(시험) 리눅스 방식을 쓴다.
WIN = sys.platform == 'win32'
if WIN:
    import ctypes as _C, winreg as _R
    from ctypes import wintypes as _W

    class _MEM(_C.Structure):
        _fields_ = [('dwLength', _W.DWORD), ('dwMemoryLoad', _W.DWORD), ('ullTotalPhys', _C.c_uint64), ('ullAvailPhys', _C.c_uint64), ('ullTotalPageFile', _C.c_uint64),
                    ('ullAvailPageFile', _C.c_uint64), ('ullTotalVirtual', _C.c_uint64), ('ullAvailVirtual', _C.c_uint64), ('ullAvailExtendedVirtual', _C.c_uint64)]

    class _POWER(_C.Structure):
        _fields_ = [('ACLineStatus', _C.c_ubyte), ('BatteryFlag', _C.c_ubyte), ('BatteryLifePercent', _C.c_ubyte), ('SystemStatusFlag', _C.c_ubyte),
                    ('BatteryLifeTime', _W.DWORD), ('BatteryFullLifeTime', _W.DWORD)]

    def _bios():
        """레지스트리의 BIOS 정보 — 리눅스 /sys/class/dmi/id 와 같은 SMBIOS 값이다."""
        out = {}
        try:
            with _R.OpenKey(_R.HKEY_LOCAL_MACHINE, r'HARDWARE\DESCRIPTION\System\BIOS') as k:
                for name in ('SystemManufacturer', 'SystemProductName', 'BIOSVendor', 'BaseBoardManufacturer', 'SystemFamily', 'BaseBoardProduct'):
                    try:
                        out[name] = str(_R.QueryValueEx(k, name)[0]).strip()
                    except OSError:
                        out[name] = ''
        except OSError:
            pass
        return out

    def _win_times():
        """(전체, 쉰 시간) — 1/100초 단위로 맞춘다(리눅스 /proc/stat 의 단위)."""
        idle, kern, user = _W.FILETIME(), _W.FILETIME(), _W.FILETIME()
        if not _C.windll.kernel32.GetSystemTimes(_C.byref(idle), _C.byref(kern), _C.byref(user)):
            return None
        v = lambda f: (f.dwHighDateTime << 32 | f.dwLowDateTime) // 100_000
        return v(kern) + v(user), v(idle)       # 커널 시간에 쉰 시간이 들어 있다

# 이용 조건이 채굴을 금지하거나 사전 허가를 요구하는 곳. 확인하지 못한 곳도 허락으로 보지 않는다.
CLOUDS = {'vultr': 'Vultr', 'digitalocean': 'DigitalOcean', 'amazon': 'AWS', 'linode': 'Linode', 'akamai': 'Linode', 'hetzner': 'Hetzner', 'google': 'Google Cloud',
          'oraclecloud': 'Oracle Cloud', 'alibaba': 'Alibaba Cloud', 'tencent': 'Tencent Cloud', 'ovh': 'OVH', 'scaleway': 'Scaleway', 'upcloud': 'UpCloud', 'contabo': 'Contabo', 'openstack': 'OpenStack 클라우드'}
AZURE_TAG = '7783-7084-3265-9085-8269-3286-77'  # 마이크로소프트 Azure 가상머신의 고정 표식. 일반 Hyper-V 와 구별된다.
VIRTUAL = ('qemu', 'kvm', 'vmware', 'virtualbox', 'innotek', 'xen', 'microsoft corporation virtual', 'bochs', 'parallels')


def _read(p):
    try:
        return pathlib.Path(p).read_text(errors='replace').strip()
    except OSError:
        return ''


def machine(root='/'):
    """('cloud', 이름) | ('virtual', 설명) | ('unknown', '') | ('physical', '')"""
    if WIN and root == '/':
        b = _bios()
        f = {'sys_vendor': b.get('SystemManufacturer', ''), 'product_name': b.get('SystemProductName', ''), 'bios_vendor': b.get('BIOSVendor', ''),
             'board_vendor': b.get('BaseBoardManufacturer', ''), 'product_family': b.get('SystemFamily', '')}
    else:
        d = pathlib.Path(root) / 'sys/class/dmi/id'
        f = {k: _read(d / k) for k in ('sys_vendor', 'product_name', 'bios_vendor', 'board_vendor', 'chassis_vendor', 'chassis_asset_tag', 'product_family')}
    text = ' '.join(f.values()).lower()
    if AZURE_TAG in text:
        return 'cloud', 'Azure'
    for k, name in CLOUDS.items():
        if k in text:
            return 'cloud', name
    # Windows 는 «하이퍼바이저 있음» 표시를 쓰지 않는다: 메모리 무결성·WSL 을 켠 실제 PC 도 Hyper-V 위에서 돌아 그 표시가 켜진다.
    # 가상 기계인지는 제조사·제품명(VMware·VirtualBox·QEMU·«Virtual Machine» 등)으로만 본다.
    cpu = '' if WIN and root == '/' else _read(pathlib.Path(root) / 'proc/cpuinfo')
    if WIN and root == '/' and 'virtual machine' in text:
        return 'virtual', f['sys_vendor'] or 'Hyper-V'
    if any(v in text for v in VIRTUAL) or ' hypervisor' in cpu:
        return 'virtual', f['sys_vendor'] or 'hypervisor'
    if not any(f.values()):
        board = _read(pathlib.Path(root) / 'proc/device-tree/model')  # ARM 보드에는 DMI 가 없다
        return ('physical', board.rstrip('\0')) if board else ('unknown', '')
    return 'physical', ''


def temperature(root='/'):
    """가장 뜨거운 센서(℃). 센서가 없으면 None."""
    if WIN and root == '/':
        return None      # 일반 사용자 권한으로 읽을 수 있는 표준 온도 API 가 Windows 에는 없다 — «모름»(멈추지도, 괜찮다고 하지도 않는다)
    base, seen = pathlib.Path(root) / 'sys/class', []
    for p in [*base.glob('thermal/thermal_zone*/temp'), *base.glob('hwmon/hwmon*/temp*_input')]:
        try:
            v = int(_read(p)) / 1000
        except ValueError:
            continue
        if 0 < v < 150:  # 고장 난 센서는 0, 음수, 터무니없는 값을 낸다
            seen.append(v)
    return max(seen, default=None)


def win_power(ok, ac_line, battery_flag):
    """GetSystemPowerStatus 결과 → True(배터리)·False(전원 연결)·None(모름). 모르면 채굴하지 않는다(fail-closed).
    ACLineStatus: 0 빠짐, 1 연결, 255 모름. BatteryFlag 128 = 시스템 배터리 없음(데스크톱)."""
    if not ok:
        return None
    if ac_line == 0:
        return True
    if ac_line == 1:
        return False
    return False if battery_flag == 128 else None   # 배터리가 없는 기계는 배터리로 돌 수 없다


def on_battery(root='/'):
    """배터리로 돌고 있으면 True. 배터리가 없는 기계는 False. Windows 에서 전원 상태를 못 읽으면 None(모름)."""
    if WIN and root == '/':
        p = _POWER()
        ok = bool(_C.windll.kernel32.GetSystemPowerStatus(_C.byref(p)))
        return win_power(ok, p.ACLineStatus, p.BatteryFlag)
    online, batteries = [], []
    for s in sorted((pathlib.Path(root) / 'sys/class/power_supply').glob('*')):
        kind = _read(s / 'type')
        if kind in ('Mains', 'USB') and _read(s / 'online'):
            online.append(_read(s / 'online') == '1')
        elif kind == 'Battery' and _read(s / 'scope') != 'Device':  # 마우스·키보드 배터리는 뺀다
            batteries.append(_read(s / 'status'))
    if not batteries:
        return False
    return not any(online) if online else 'Discharging' in batteries


class OtherLoad:
    """이 채굴기를 뺀 나머지가 쓰는 CPU 비율(0~1). 사람이나 다른 일이 쓰고 있으면 비켜 주기 위해 본다."""
    def __init__(self, root='/'):
        self.p, self.last, self.win = pathlib.Path(root) / 'proc/stat', None, WIN and root == '/'
        self.sample()

    def sample(self, own=None):
        own = time.process_time() if own is None else own
        if self.win:
            t = _win_times()
            if t is None:
                return None
            total, idle = t
        else:
            try:
                v = [int(x) for x in _read(self.p).splitlines()[0].split()[1:9]]
            except (IndexError, ValueError):
                return None
            total, idle = sum(v), v[3] + v[4]
        prev, self.last = self.last, (total, idle, own)
        if not prev or total - prev[0] < 100:  # 1초치보다 짧으면 판단하지 않는다
            if prev:
                self.last = prev
            return None
        busy = (total - prev[0]) - (idle - prev[1])
        return max(0.0, min(1.0, (busy - (own - prev[2]) * 100) / (total - prev[0])))


def available_mb(root='/'):
    if WIN and root == '/':
        m = _MEM(); m.dwLength = _C.sizeof(_MEM)
        return m.ullAvailPhys >> 20 if _C.windll.kernel32.GlobalMemoryStatusEx(_C.byref(m)) else 0
    for l in _read(pathlib.Path(root) / 'proc/meminfo').splitlines():
        if l.startswith('MemAvailable'):
            return int(l.split()[1]) // 1024
    return 0


FAST_MB, LIGHT_MB = 2350, 270


def pick_fast(mode, free_mb, margin_mb):
    """auto 는 빠른 방식을 쓰고도 여유의 두 배가 남을 때만 빠른 방식을 고른다."""
    return mode == 'fast' or mode == 'auto' and free_mb >= FAST_MB + 2 * margin_mb


def allowed(chain, interval, root='/', permitted=False):
    """이 기계에서 채굴해도 되는가 → (가능, 이유).
    가짜 망(labreg)을 간격을 두고 한 번씩만 푸는 시험은 CPU 를 거의 쓰지 않고 값어치도 없어 어디서나 된다."""
    if chain == 'labreg' and interval:
        return True, '시험망 저부하 방식'
    kind, name = machine(root)
    if kind == 'cloud' and not permitted:
        return False, f'{name} 서버입니다. 대부분의 클라우드가 채굴을 금지하므로 시작하지 않습니다'
    if kind in ('virtual', 'unknown') and not permitted:
        return False, f'가상 서버이거나 종류를 알 수 없습니다({name or "정보 없음"}). 제공자가 채굴을 허락했을 때만 주인이 허가할 수 있습니다'
    return True, '주인이 제공자의 허락을 확인함' if kind != 'physical' else ''
