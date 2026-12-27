"""Commands for a sleeping battery device: the hub holds them until it wakes.

Real ETCore.cpp + real hub.py on loopback. A simulated deep sleep is the device
process ending; waking is starting it again with the same RTC file (see
test_sleepy.py).

Run: sh sim/run-tests.sh
"""
from __future__ import annotations

import asyncio
import json
import os
import tempfile
import time
import unittest

from harness import Device, MemoryCounterStore, make_hub, wait_for
from test_etcore import PSK, packets

SLEEP_S = 1


class HeldCommands(unittest.IsolatedAsyncioTestCase):
    _next_ip = 200

    async def asyncSetUp(self):
        HeldCommands._next_ip += 1
        self.ip = f"127.0.0.{HeldCommands._next_ip}"
        self.devices: list[Device] = []
        self.hubs = []
        self.store = MemoryCounterStore()
        self.tmp = tempfile.TemporaryDirectory()
        self.rtc = os.path.join(self.tmp.name, "rtc.bin")

    async def asyncTearDown(self):
        for d in self.devices:
            d.stop()
        for h in self.hubs:
            await h.async_stop()
        self.tmp.cleanup()

    async def hub(self):
        h = make_hub(asyncio.get_running_loop(), PSK, self.store)
        await h.async_start()
        self.hubs.append(h)
        await asyncio.sleep(0.2)
        return h

    async def wake(self, limit=6.0):
        """One wake. Returns (device, hub_confirmed). Like a real device, a wake
        comes at least SLEEP_S after the previous one went to sleep."""
        if self.devices:
            await asyncio.sleep(SLEEP_S + 0.1)
        env = {"ETCORE_SIM_SLEEP": str(SLEEP_S), "ETCORE_SIM_RTC": self.rtc, "ETCORE_SIM_RICH": "1"}
        d = Device("soil1", "sensor.moisture", self.ip, PSK, env=env)
        self.devices.append(d)
        self.assertTrue(await wait_for(lambda: d.proc.poll() is not None, limit), "device never went to sleep")
        line = next((l for l in d.poll_lines() if l.startswith("SLEEP ")), None)
        self.assertIsNotNone(line, f"no SLEEP line: {d.lines}")
        return d, line.split()[1] == "1"

    @staticmethod
    def events(hub, name):
        return [e for _, n, e in hub.hass.bus.events if n == name]

    def cmds_sent(self, hub):
        return packets(hub.rec.tx, self.ip, "cmd")

    async def asleep(self, hub):
        """Cold boot, then let the device go to sleep."""
        _, confirmed = await self.wake()
        self.assertTrue(confirmed)
        self.assertTrue(await wait_for(lambda: hub.devices["soil1"].get("sleep_until"), 2.0))

    async def test_command_to_sleeping_device_is_held_then_delivered_on_wake(self):
        hub = await self.hub()
        await self.asleep(hub)
        cmd_id = hub.send_command("soil1", "sensor.moisture", {"calibrate": 1})
        self.assertIsNotNone(cmd_id, "a held command still gets a cmd_id")
        await asyncio.sleep(1.2)  # longer than all retries would take
        self.assertEqual(self.cmds_sent(hub), [], "sent to a device that is asleep")
        self.assertEqual(self.events(hub, "etcore_command_failed"), [], "failed instead of being held")
        diag = {d["id"]: d for d in hub.get_diag_snapshot()["devices"]}["soil1"]
        self.assertEqual(diag["held_commands"], 1)
        held = diag["held"][0]
        self.assertEqual(set(held), {"cmd_id", "class", "held_s", "expires_in", "wakes", "max_wakes"})
        self.assertEqual(held["wakes"], 0)
        self.assertGreater(held["expires_in"], 0)

        d, _ = await self.wake()
        got = [json.loads(c) for c in d.commands()]
        self.assertEqual([c.get("calibrate") for c in got], [1], f"not delivered on wake: {d.lines}")
        self.assertEqual(got[0].get("cmd_id"), cmd_id, "the held command kept its cmd_id")
        self.assertTrue(await wait_for(lambda: hub.devices["soil1"].get("stats", {}).get("acked", 0) >= 1, 2.0))
        diag = {d["id"]: d for d in hub.get_diag_snapshot()["devices"]}["soil1"]
        self.assertEqual(diag["held_commands"], 0)

    async def test_device_stays_awake_until_held_commands_arrive(self):
        # A busy HA can take a while to send the held commands after its answer.
        # The device's 30 ms linger alone would miss them: the announce says how
        # many are coming, and the device waits for them (up to its timeout).
        hub = await self.hub()
        await self.asleep(hub)
        hub.held_flush_delay = 0.3
        hub.send_command("soil1", "sensor.moisture", {"a": 1})
        hub.send_command("soil1", "sensor.moisture", {"b": 2})
        d, confirmed = await self.wake()
        self.assertTrue(confirmed, "wake not confirmed")
        got = [json.loads(c) for c in d.commands()]
        self.assertEqual([("a" in c, "b" in c) for c in got], [(True, False), (False, True)],
                         f"held commands missed or out of order: {d.lines}")

    async def test_queue_keeps_the_newest_eight(self):
        hub = await self.hub()
        await self.asleep(hub)
        for i in range(10):
            hub.send_command("soil1", "sensor.moisture", {"n": i})
        failed = self.events(hub, "etcore_command_failed")
        self.assertEqual([f["payload"].get("n") for f in failed], [0, 1], "oldest should be dropped")
        self.assertTrue(all(f.get("reason") == "held_queue_full" for f in failed))
        d, _ = await self.wake()
        self.assertEqual([json.loads(c)["n"] for c in d.commands()], list(range(2, 10)))

    async def test_held_command_expires(self):
        hub = await self.hub()
        await self.asleep(hub)
        hub.held_max_age = 0.2
        hub.send_command("soil1", "sensor.moisture", {"old": 1})
        await asyncio.sleep(0.4)
        d, _ = await self.wake()
        self.assertEqual(d.commands(), [], "an expired command was delivered")
        failed = self.events(hub, "etcore_command_failed")
        self.assertEqual([f.get("reason") for f in failed], ["held_expired"])

    async def test_command_that_missed_the_device_falling_asleep_is_held(self):
        hub = await self.hub()
        await self.asleep(hub)
        # The hub thinks it is still awake (its final lease was lost): the command
        # is sent, nobody acks it, and instead of failing it waits for the wake.
        dev = hub.devices["soil1"]
        dev.pop("sleep_until", None)
        dev["last_seen"] = time.time()
        hub.send_command("soil1", "sensor.moisture", {"late": 1})
        self.assertTrue(await wait_for(lambda: len(self.cmds_sent(hub)) >= 3, 3.0), "was not tried")
        await asyncio.sleep(0.5)
        self.assertEqual(self.events(hub, "etcore_command_failed"), [])
        d, _ = await self.wake()
        self.assertEqual([json.loads(c).get("late") for c in d.commands()], [1])

    async def test_always_on_device_is_unchanged(self):
        hub = await self.hub()
        d = Device("relay1", "switch.relay", self.ip, PSK)
        self.devices.append(d)
        self.assertTrue(await wait_for(lambda: hub.devices.get("relay1", {}).get("online"), 5.0))
        d.kill()
        hub.send_command("relay1", "switch.relay", {"on": True})
        self.assertTrue(await wait_for(lambda: self.events(hub, "etcore_command_failed"), 3.0),
                        "an always-on device's unacked command must still fail")
        self.assertNotIn("reason", self.events(hub, "etcore_command_failed")[0])


if __name__ == "__main__":
    unittest.main()
