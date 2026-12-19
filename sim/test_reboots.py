"""Restart history per board: counted from the boot id each packet carries.

Run: sh sim/run-tests.sh picks up test_etcore.py only; run this one with
PYTHONPATH=sim python3 -m unittest -v sim/test_reboots.py after sim/build.sh."""
import asyncio
import sys
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from harness import Device, MemoryCounterStore, MemoryRebootStore, make_hub, wait_for  # noqa: E402
from test_etcore import PSK  # noqa: E402

sys.path.insert(0, str(Path(__file__).parent.parent / "homeassistant" / "custom_components" / "etcore"))
from reboots import RebootLog  # noqa: E402


class RebootLogRules(unittest.TestCase):
    def test_first_sight_is_not_a_restart(self):
        log = RebootLog()
        self.assertIsNone(log.observe("a", "b1", 100.0, {}))
        self.assertIsNone(log.observe("a", "b1", 102.0, {"last_seen": 100.0}))
        self.assertEqual(log.summary("a", 200.0)["count"], 0)

    def test_new_boot_counts_and_classifies(self):
        log = RebootLog()
        log.observe("a", "b1", 100.0, {})
        e = log.observe("a", "b2", 130.0, {"last_seen": 110.0, "uptime": 50, "uptime_at": 108.0})
        self.assertEqual(e["silent_for"], 20.0)
        self.assertEqual(e["ran_for"], 52)
        self.assertNotIn("planned", e)
        e = log.observe("a", "b3", 200.0, {"last_seen": 195.0, "bye_at": 195.0})
        self.assertTrue(e["planned"])
        s = log.summary("a", 210.0)
        self.assertEqual((s["count"], s["last_24h"], s["unplanned_24h"]), (2, 2, 1))
        self.assertEqual(s["history"][0]["ts"], 200.0)  # newest first

    def test_boot_loop_after_a_planned_restart_is_not_planned(self):
        log = RebootLog()
        dev = {"last_seen": 100.0}
        log.observe("a", "b1", 100.0, dev)
        dev["bye_at"] = 101.0
        self.assertTrue(log.observe("a", "b2", 104.0, dev)["planned"])
        dev.pop("bye_at")  # the hub clears it once used
        dev["last_seen"] = 105.0
        self.assertNotIn("planned", log.observe("a", "b3", 114.0, dev))

    def test_restart_while_ha_was_off(self):
        log = RebootLog()
        log.observe("a", "b1", 100.0, {})
        saved = log.export()
        log2 = RebootLog()
        log2.restore(saved)
        self.assertIsNone(log2.observe("a", "b1", 500.0, {}))           # same boot after HA restart
        e = log2.observe("a", "b2", 600.0, {})                          # new boot, first packet this run
        self.assertTrue(e["while_ha_off"])

    def test_history_is_capped_and_bad_files_ignored(self):
        log = RebootLog()
        log.observe("a", "b0", 0.0, {})
        for i in range(1, 30):
            log.observe("a", f"b{i}", float(i), {"last_seen": i - 0.5})
        self.assertEqual(len(log.data["a"]["history"]), 20)
        self.assertEqual(log.summary("a", 30.0)["count"], 29)
        log.restore({"a": "junk", 5: {}, "b": {"boot": 7, "history": [{"ts": "x"}, {"ts": 1.0}]}})
        self.assertEqual(list(log.data), ["b"])
        self.assertIsNone(log.data["b"]["boot"])
        self.assertEqual(len(log.data["b"]["history"]), 1)


class RebootsOnTheWire(unittest.IsolatedAsyncioTestCase):
    _ip = 200

    def ip(self):
        RebootsOnTheWire._ip += 1
        return f"127.0.0.{RebootsOnTheWire._ip}"

    async def asyncSetUp(self):
        self.devices, self.hubs = [], []
        self.seq_store, self.rb_store = MemoryCounterStore(), MemoryRebootStore()

    async def asyncTearDown(self):
        for d in self.devices:
            d.stop()
        for h in self.hubs:
            await h.async_stop()

    async def hub(self):
        h = make_hub(asyncio.get_running_loop(), PSK, self.seq_store, reboot_store=self.rb_store)
        await h.async_start()
        self.hubs.append(h)
        await asyncio.sleep(0.2)
        return h

    def device(self, dev_id, ip):
        d = Device(dev_id, "switch.relay", ip, PSK, lease_ms=500)
        self.devices.append(d)
        return d

    @staticmethod
    def count(hub, dev_id):
        return hub.reboots.summary(dev_id, time.time())["count"]

    async def test_crash_counts_ha_restart_does_not_bye_is_planned(self):
        hub = await self.hub()
        ip = self.ip()
        d1 = self.device("rbA", ip)
        self.assertTrue(await wait_for(lambda: hub.devices.get("rbA", {}).get("online"), 5))
        await asyncio.sleep(1.2)  # a few leases, so uptime is known
        self.assertEqual(self.count(hub, "rbA"), 0)

        d1.kill()                                  # crash / power cut: no bye
        await asyncio.sleep(0.5)
        self.device("rbA", ip)
        self.assertTrue(await wait_for(lambda: self.count(hub, "rbA") == 1, 8), "crash restart not counted")
        last = hub.reboots.summary("rbA", time.time())["last"]
        self.assertNotIn("planned", last)
        self.assertGreater(last["silent_for"], 0.3)
        self.assertIn("ran_for", last)
        ev = [e for _, n, e in hub.hass.bus.events if n == "etcore_device_restarted"]
        self.assertEqual(len(ev), 1)
        # saved within a few seconds (not only by the 60 s timer or on a clean stop),
        # although leases keep arriving every 0.5 s
        self.assertTrue(await wait_for(lambda: (self.rb_store.data or {}).get("rbA", {}).get("count") == 1, 7),
                        "restart not saved soon: a power cut now would lose it")

        # Home Assistant restarts: the board says hello again with the same boot id.
        await hub.async_stop()
        self.hubs.remove(hub)
        self.assertGreater(self.rb_store.saves, 0, "history not saved on stop")
        hub2 = await self.hub()
        self.assertTrue(await wait_for(lambda: hub2.devices.get("rbA", {}).get("name"), 6), "no hello after HA restart")
        await asyncio.sleep(1.0)
        self.assertEqual(self.count(hub2, "rbA"), 1, "an HA restart was counted as a board restart")

        # Planned restart: bye first.
        self.devices[-1].stop()
        await asyncio.sleep(0.3)
        self.device("rbA", ip)
        self.assertTrue(await wait_for(lambda: self.count(hub2, "rbA") == 2, 8), "planned restart not counted")
        self.assertTrue(hub2.reboots.summary("rbA", time.time())["last"].get("planned"))
        diag = next(x for x in hub2.get_diag_snapshot()["devices"] if x["id"] == "rbA")
        self.assertEqual(diag["restarts"]["count"], 2)
        self.assertEqual(diag["restarts"]["unplanned_24h"], 1)

    async def test_restart_while_ha_is_down_is_counted(self):
        hub = await self.hub()
        ip = self.ip()
        d1 = self.device("rbB", ip)
        self.assertTrue(await wait_for(lambda: hub.devices.get("rbB", {}).get("online"), 5))
        await hub.async_stop()
        self.hubs.remove(hub)
        d1.kill()
        self.device("rbB", ip)                     # board restarts while HA is off
        await asyncio.sleep(0.5)
        hub2 = await self.hub()
        self.assertTrue(await wait_for(lambda: self.count(hub2, "rbB") == 1, 8), "restart during HA downtime missed")
        self.assertTrue(hub2.reboots.summary("rbB", time.time())["last"].get("while_ha_off"))


    async def test_restart_command_restarts_board_and_is_planned(self):
        hub = await self.hub()
        ip = self.ip()
        d1 = self.device("rbC", ip)
        self.assertTrue(await wait_for(lambda: "restart" in (hub.devices.get("rbC", {}).get("features") or []), 5),
                        "encrypted board does not offer restart")
        await asyncio.sleep(1.2)
        hub.send_command("rbC", "switch.relay", {"_sys": "restart"})
        self.assertTrue(await wait_for(lambda: d1.proc.poll() is not None, 3), "board did not restart")
        self.assertIn("RESTART", "\n".join(d1.poll_lines()))
        self.assertEqual(hub._cmd_fail_count, 0)
        self.assertTrue(await wait_for(lambda: not hub.devices["rbC"]["online"], 1.0), "no bye before the restart")
        await asyncio.sleep(0.6)
        self.assertFalse(hub.devices["rbC"]["online"], "the board came back online between its bye and the restart")
        self.assertTrue(any(e.get("type") == "bye" and e.get("id") == "rbC" for e in hub._events), "bye not received")
        self.device("rbC", ip)                     # power-up after the restart
        self.assertTrue(await wait_for(lambda: self.count(hub, "rbC") == 1, 8), "restart not counted")
        self.assertTrue(hub.reboots.summary("rbC", time.time())["last"].get("planned"))
        # new firmware crash-loops right after: that is NOT explained by the earlier bye
        await asyncio.sleep(1.0)
        self.devices[-1].kill()
        await asyncio.sleep(0.3)
        self.device("rbC", ip)
        self.assertTrue(await wait_for(lambda: self.count(hub, "rbC") == 2, 8), "crash after planned restart not counted")
        self.assertNotIn("planned", hub.reboots.summary("rbC", time.time())["last"])

    async def test_board_can_refuse_remote_restart(self):
        hub = await self.hub()
        d = Device("rbD", "switch.relay", self.ip(), PSK, lease_ms=500, env={"ETCORE_SIM_NORESTART": "1"})
        self.devices.append(d)
        self.assertTrue(await wait_for(lambda: hub.devices.get("rbD", {}).get("name"), 5))
        self.assertNotIn("restart", hub.devices["rbD"].get("features") or [])
        hub.send_command("rbD", "switch.relay", {"_sys": "restart"})
        await asyncio.sleep(1.5)
        self.assertIsNone(d.proc.poll(), "board restarted although its sketch forbids it")
        self.assertTrue(hub.devices["rbD"]["online"])

    async def test_plain_board_never_offers_restart(self):
        h = make_hub(asyncio.get_running_loop(), None, MemoryCounterStore(), reboot_store=MemoryRebootStore())
        await h.async_start()
        self.hubs.append(h)
        d = Device("rbE", "switch.relay", self.ip(), None, lease_ms=500)
        self.devices.append(d)
        self.assertTrue(await wait_for(lambda: h.devices.get("rbE", {}).get("name"), 5))
        self.assertNotIn("restart", h.devices["rbE"].get("features") or [])
        h.send_command("rbE", "switch.relay", {"_sys": "restart"})
        await asyncio.sleep(1.5)
        self.assertIsNone(d.proc.poll(), "an unencrypted board restarted on a plain command")


if __name__ == "__main__":
    unittest.main()
