#!/usr/bin/env python3
"""채굴 보호 장치 시험. 가짜 /sys, /proc 만 쓴다(실제 온도 센서·배터리 기계에서는 확인하지 않았다)."""
import pathlib, sys, tempfile, unittest
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / 'miner'))
import guard


class T(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.TemporaryDirectory(); self.r = pathlib.Path(self.t.name)

    def tearDown(self):
        self.t.cleanup()

    def put(self, **f):
        for k, v in f.items():
            p = self.r / k.replace('__', '/'); p.parent.mkdir(parents=True, exist_ok=True); p.write_text(str(v))

    def dmi(self, **f):
        for k, v in f.items():
            p = self.r / 'sys/class/dmi/id' / k; p.parent.mkdir(parents=True, exist_ok=True); p.write_text(v + '\n')

    def test_clouds(self):
        for vendor, want in (('Vultr', 'Vultr'), ('DigitalOcean', 'DigitalOcean'), ('Amazon EC2', 'AWS'), ('Google', 'Google Cloud'), ('Hetzner', 'Hetzner'), ('Akamai', 'Linode'), ('Alibaba Cloud', 'Alibaba Cloud')):
            self.dmi(sys_vendor=vendor)
            self.assertEqual(guard.machine(self.r), ('cloud', want))
            self.assertFalse(guard.allowed('lab', 0, self.r)[0]); self.assertFalse(guard.allowed('labreg', 0, self.r)[0])
            self.assertTrue(guard.allowed('labreg', 60, self.r)[0]); self.assertFalse(guard.allowed('lab', 60, self.r)[0])
            self.assertTrue(guard.allowed('lab', 0, self.r, permitted=True)[0])

    def test_azure_and_plain_hyperv_differ(self):
        self.dmi(sys_vendor='Microsoft Corporation', product_name='Virtual Machine', chassis_asset_tag='7783-7084-3265-9085-8269-3286-77')
        self.assertEqual(guard.machine(self.r), ('cloud', 'Azure'))
        self.dmi(chassis_asset_tag='1234'); self.put(proc__cpuinfo='flags : fpu hypervisor sse')
        self.assertEqual(guard.machine(self.r)[0], 'virtual')

    def test_unknown_is_not_permission(self):
        self.assertEqual(guard.machine(self.r)[0], 'unknown'); self.assertFalse(guard.allowed('lab', 0, self.r)[0])

    def test_physical(self):
        self.dmi(sys_vendor='LENOVO', product_name='20XW'); self.put(proc__cpuinfo='flags : fpu sse'); self.assertTrue(guard.allowed('lab', 0, self.r)[0])

    def test_arm_board(self):
        p = self.r / 'proc/device-tree/model'; p.parent.mkdir(parents=True); p.write_text('Raspberry Pi 5\0'); self.assertEqual(guard.machine(self.r)[0], 'physical')

    def test_temperature(self):
        self.assertIsNone(guard.temperature(self.r))
        self.put(sys__class__thermal__thermal_zone0__temp='41000', sys__class__thermal__thermal_zone1__temp='-273000', sys__class__hwmon__hwmon0__temp1_input='67500', sys__class__hwmon__hwmon1__temp1_input='x')
        self.assertEqual(guard.temperature(self.r), 67.5)

    def test_battery(self):
        b = 'sys/class/power_supply/'
        self.assertFalse(guard.on_battery(self.r))
        def w(**f): [((self.r / b / k.replace('__', '/')).parent.mkdir(parents=True, exist_ok=True), (self.r / b / k.replace('__', '/')).write_text(v)) for k, v in f.items()]
        w(mouse__type='Battery', mouse__scope='Device', mouse__status='Discharging'); self.assertFalse(guard.on_battery(self.r))
        w(BAT0__type='Battery', BAT0__status='Discharging'); self.assertTrue(guard.on_battery(self.r))
        w(AC__type='Mains', AC__online='1'); self.assertFalse(guard.on_battery(self.r))
        w(AC__online='0'); self.assertTrue(guard.on_battery(self.r))

    def test_windows_power_unknown_blocks(self):
        P = guard.win_power
        self.assertIsNone(P(False, 1, 0))         # 조회 실패 → 모름
        self.assertTrue(P(True, 0, 1))            # 어댑터 빠짐
        self.assertFalse(P(True, 1, 128))         # 연결됨
        self.assertFalse(P(True, 255, 128))       # 모름이어도 배터리 없는 데스크톱
        self.assertIsNone(P(True, 255, 1))        # 배터리가 있는데 전원 상태 모름
        self.assertIsNone(P(True, 255, 255))

    def test_other_load_excludes_self(self):
        s = lambda busy, idle: self.put(proc__stat=f'cpu  {busy} 0 0 {idle} 0 0 0 0 0 0\n')
        s(0, 0); o = guard.OtherLoad(self.r); o.last = (0, 0, 0)
        s(800, 200); self.assertAlmostEqual(o.sample(own=3.0), 0.5)
        s(820, 220); self.assertIsNone(o.sample(own=3.0))          # 너무 짧은 구간
        s(1800, 200); self.assertAlmostEqual(o.sample(own=3.0), 1.0)  # 짧은 구간은 버리지 않고 이어서 센다

    def test_memory_mode(self):
        self.assertFalse(guard.pick_fast('auto', 2400, 300)); self.assertTrue(guard.pick_fast('auto', 2950, 300)); self.assertFalse(guard.pick_fast('light', 99999, 0)); self.assertTrue(guard.pick_fast('fast', 0, 0))


unittest.main()
