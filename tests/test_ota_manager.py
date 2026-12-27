import copy,importlib.util,sys,unittest
from pathlib import Path
s=importlib.util.spec_from_file_location('ota_manager_test',Path(__file__).parents[1]/'tools/ota_manager.py');m=importlib.util.module_from_spec(s);s.loader.exec_module(m)
class AdapterTests(unittest.TestCase):
 def fixture(self):
  return {'hubs':[{'entry_id':'hub','encrypted':True,'devices':[{'id':'bench','online':True,'rx_session':'authenticated-session','boot':'b','last_addr':'127.0.0.1','hello':{'fw':'v1','hardware_id':'bench-chip','hardware':{},'ota':{}}}]}]}
 def test_authenticated_metadata_is_used_without_guessing_board(self):
  d=m.snapshot_from_diag(self.fixture(),'bench');self.assertTrue(d['authenticated']);self.assertEqual(d['hub_id'],'hub');self.assertEqual(d['hardware'],{})
  with self.assertRaises(ValueError):m.workflow.target(d)
 def test_plain_hub_and_unproven_device_rejected(self):
  for missing in ['encrypted','rx_session']:
   diag=self.fixture()
   if missing=='encrypted':diag['hubs'][0]['encrypted']=False
   else:diag['hubs'][0]['devices'][0].pop('rx_session')
   self.assertFalse(m.snapshot_from_diag(diag,'bench')['authenticated'])
 def test_unknown_or_ambiguous_target_rejected(self):
  d=self.fixture()
  with self.assertRaises(ValueError):m.snapshot_from_diag(d,'other')
  d['hubs'].append(copy.deepcopy(d['hubs'][0]))
  with self.assertRaises(ValueError):m.snapshot_from_diag(d,'bench')
 def test_ota_ready_alone_is_not_permission_to_upload(self):
  d=m.snapshot_from_diag(self.fixture(),'bench');d['ota']={'type':'arduino','ready':True,'password_protected':True,'port':3232}
  with self.assertRaises(ValueError):m.workflow.target(d)
if __name__=='__main__':unittest.main()
