import unittest
from queue import Queue

from clicker import tv
from clicker.tv import TvMonitor, parse_physical_address, parse_power_status

# Shaped like cec-ctl's output.
REPLY_ON = """Transmit from Playback Device 1 to TV (4 to 0):
GIVE_DEVICE_POWER_STATUS (0x8f)
    Received from TV (0 to 4): REPORT_POWER_STATUS (0x90):
        pwr-state: on (0x00)
"""
REPLY_STANDBY = REPLY_ON.replace("on (0x00)", "standby (0x01)")
REPLY_WAKING = REPLY_ON.replace("on (0x00)", "in transition from standby to on (0x02)")
REPLY_NONE = """Transmit from Playback Device 1 to TV (4 to 0):
GIVE_DEVICE_POWER_STATUS (0x8f)
    Tx, Not Acknowledged (4), Max Retries
"""
ADAPTER = """Driver Info:
        Driver Name                : vc4_hdmi
        Physical Address           : 1.0.0.0
        Logical Address Mask       : 0x0010
"""


class ParseTests(unittest.TestCase):
    def test_power_status(self):
        self.assertEqual(parse_power_status(REPLY_ON), "on")
        self.assertEqual(parse_power_status(REPLY_STANDBY), "standby")
        self.assertEqual(parse_power_status(REPLY_WAKING), "on")
        self.assertIsNone(parse_power_status(REPLY_NONE))
        self.assertIsNone(parse_power_status(""))

    def test_physical_address(self):
        self.assertEqual(parse_physical_address(ADAPTER), "1.0.0.0")
        self.assertIsNone(parse_physical_address(ADAPTER.replace("1.0.0.0", "f.f.f.f")))


class FakeCec:
    def __init__(self, reply):
        self.reply = reply
        self.calls = []

    def __call__(self, args):
        self.calls.append(args)
        if "--give-device-power-status" in args:
            return self.reply
        if args == ["-d", "/dev/cec0"]:
            return ADAPTER
        return ""


class MonitorTests(unittest.TestCase):
    def test_poll_reports_state_and_learns_cec_works(self):
        q, cec = Queue(), FakeCec(REPLY_NONE)
        m = TvMonitor("/dev/cec0", q, 20, run=cec)
        m.poll_once()
        self.assertTrue(q.empty())
        self.assertFalse(m.cec_works)
        cec.reply = REPLY_STANDBY
        m.poll_once()
        self.assertEqual(q.get_nowait(), {"event": "clicker-tv", "state": "standby"})
        self.assertTrue(m.cec_works)

    def test_waits_long_enough_for_a_waking_tv(self):
        # A TV that is just waking up took 1.7 s to answer; cec-ctl's own
        # default is to give up after 1 s.
        cec = FakeCec(REPLY_ON)
        TvMonitor("/dev/cec0", Queue(), 3, run=cec).query()
        args = cec.calls[0]
        self.assertGreaterEqual(int(args[args.index("--timeout") + 1]), 2500)

    def test_checks_every_few_seconds_by_default(self):
        from clicker.config import Config
        self.assertLessEqual(Config().cec_poll_seconds, 5)

    def test_switch_input(self):
        cec = FakeCec(REPLY_ON)
        m = TvMonitor("/dev/cec0", Queue(), 20, run=cec)
        m._switch_input()
        self.assertIn(["-d", "/dev/cec0", "--to", "0", "--image-view-on"], cec.calls)
        self.assertIn(["-d", "/dev/cec0", "--to", "15", "--active-source", "phys-addr=1.0.0.0"],
                      cec.calls)

    def test_poke_checks_again_soon(self):
        old = tv.POKE_DELAYS
        tv.POKE_DELAYS = (0.05, 0.1)
        try:
            q, cec = Queue(), FakeCec(REPLY_ON)
            m = TvMonitor("/dev/cec0", q, poll_seconds=3600, run=cec)
            m.start()
            q.get(timeout=2)            # the first, immediate check
            m.poke()
            q.get(timeout=2)
            q.get(timeout=2)            # two quick re-checks, long before the hour
            m.stop()
        finally:
            tv.POKE_DELAYS = old


if __name__ == "__main__":
    unittest.main()
