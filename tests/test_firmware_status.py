import importlib.util,sys,unittest
from pathlib import Path
spec=importlib.util.spec_from_file_location('firmware_status_target',Path(__file__).parents[1]/'homeassistant/custom_components/etcore/firmware_status.py');m=importlib.util.module_from_spec(spec);sys.modules[spec.name]=m;spec.loader.exec_module(m)
class FirmwareTests(unittest.TestCase):
 def ready(self):
  x=m.FirmwareStatus();x.hello(version='1.0',boot='boot1',ota_ready=True);return x
 def test_success_requires_new_boot_and_target_version(self):
  x=self.ready();x.begin('request1','1.1','a'*64);x.report('request1',phase='rebooting',progress=100);self.assertEqual(x.phase,'rebooting')
  x.hello(version='1.1',boot='boot1',ota_ready=True);self.assertEqual(x.phase,'rebooting')
  x.hello(version='1.1',boot='boot2',ota_ready=True);self.assertEqual(x.phase,'succeeded')
 def test_unexpected_version_is_failure(self):
  x=self.ready();x.begin('request1','1.1','a'*64);x.hello(version='1.0',boot='boot2',ota_ready=True);self.assertEqual(x.failure_code,'unexpected_version_after_reboot')
 def test_old_or_out_of_order_reports_do_not_change_progress(self):
  x=self.ready();x.begin('request1','1.1','a'*64);self.assertFalse(x.report('previous',phase='installing',progress=50));x.report('request1',phase='installing',progress=60);self.assertFalse(x.report('request1',phase='installing',progress=30));self.assertEqual(x.progress,60)
 def test_reject_unready_or_malformed_requests(self):
  x=m.FirmwareStatus()
  with self.assertRaises(ValueError):x.begin('r','1.1','a'*64)
  x=self.ready()
  for bad in ['bad','../image','A'*64]:
   with self.assertRaises(ValueError):x.begin('r','1.1',bad)
  x.begin('r','1.1','a'*64)
  with self.assertRaises(ValueError):x.report('r',phase='installing',progress=True)
 def test_failure_cannot_be_overridden_by_delayed_progress(self):
  x=self.ready();x.begin('r','1.1','a'*64);x.report('r',phase='failed',failure_code='write_failed');self.assertFalse(x.report('r',phase='installing',progress=100));self.assertEqual(x.phase,'failed')
if __name__=='__main__':unittest.main()
