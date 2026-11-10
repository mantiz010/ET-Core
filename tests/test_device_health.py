import importlib.util
from pathlib import Path
import sys
import unittest
p=Path(__file__).parents[1]/'homeassistant/custom_components/etcore/device_health.py'
spec=importlib.util.spec_from_file_location('device_health_test_target',p)
m=importlib.util.module_from_spec(spec);sys.modules[spec.name]=m;spec.loader.exec_module(m)

class HealthTests(unittest.TestCase):
    def test_gateway_does_not_keep_old_child_readings_fresh(self):
        for now,available in [(9,True),(10,False),(100,False)]:
            result=m.health(now=now,online=True,gateway_online=True,last_reading=0,stale_after=10)
            self.assertEqual(result.available,available)
        self.assertEqual(result.reason,m.HealthReason.STALE_READING)
    def test_missing_lease_is_not_proof_of_wifi_failure(self):
        self.assertEqual(m.health(now=5,online=False).reason,m.HealthReason.TRANSPORT_OFFLINE)
        self.assertEqual(m.health(now=5,online=False,wifi_connected=False).reason,m.HealthReason.WIFI_DISCONNECTED)
    def test_parent_failure_takes_precedence_and_recovery_reassesses_child(self):
        args=dict(now=20,online=True,last_reading=1,stale_after=5)
        self.assertEqual(m.health(**args,gateway_online=False).reason,m.HealthReason.GATEWAY_OFFLINE)
        self.assertEqual(m.health(**args,gateway_online=True).reason,m.HealthReason.STALE_READING)
        args['last_reading']=20
        self.assertTrue(m.health(**args,gateway_online=True).available)
    def test_unknown_initial_reading_and_failed_command_are_distinct(self):
        self.assertEqual(m.health(now=5,online=True,stale_after=5).reason,m.HealthReason.UNKNOWN)
        result=m.health(now=5,online=True,command_failed=True)
        self.assertTrue(result.available);self.assertEqual(result.reason,m.HealthReason.COMMAND_FAILED)
    def test_reject_invalid_clock_and_flags(self):
        for bad in [True,-1,float('nan'),float('inf'),10**1000,'5']:
            with self.assertRaises(ValueError):m.health(now=bad,online=True)
        with self.assertRaises(ValueError):m.health(now=1,online=True,last_reading=2)
        with self.assertRaises(ValueError):m.health(now=1,online=True,stale_after=0)
        with self.assertRaises(ValueError):m.health(now=1,online=1)

if __name__=='__main__':unittest.main()
