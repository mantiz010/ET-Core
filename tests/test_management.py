import asyncio,importlib,sys,types,unittest
from pathlib import Path
from types import SimpleNamespace
from homeassistant.exceptions import Unauthorized
pkg=types.ModuleType('management_target');pkg.__path__=[str(Path(__file__).parents[1]/'homeassistant/custom_components/etcore')];sys.modules[pkg.__name__]=pkg
m=importlib.import_module(pkg.__name__+'.management');f=importlib.import_module(pkg.__name__+'.firmware_status')
class ManagementTests(unittest.IsolatedAsyncioTestCase):
 def test_nonadmin_cannot_reach_any_management_handler(self):
  for handler in [m.migration_command,m.firmware_command]:
   for user in [None,SimpleNamespace(is_admin=False)]:
    with self.assertRaises(Unauthorized):handler(None,SimpleNamespace(user=user),{'id':1})
 def test_tracking_requires_confirmation_and_never_sends_commands(self):
  tracker=f.FirmwareStatus();tracker.hello(version='1.0',boot='one',ota_ready=True)
  hub=SimpleNamespace(devices={'test':{'online':True}},firmware={'test':tracker})
  hass=SimpleNamespace(data={'etcore':{'entry':hub}});msg={'device_id':'test','action':'track_update','request_id':'req','target_version':'1.1','image_sha256':'a'*64}
  with self.assertRaises(ValueError):m.firmware(hass,msg)
  result=m.firmware(hass,{**msg,'confirm':True});self.assertEqual(result['phase'],'requested');self.assertEqual(result['target_version'],'1.1')
 async def test_migration_confirmation_before_execute(self):
  from unittest.mock import AsyncMock
  manager=SimpleNamespace(execute=AsyncMock(),records={})
  hass=SimpleNamespace(data={m.KEY:{'lock':asyncio.Lock(),'manager':manager}})
  with self.assertRaises(ValueError):await m.migrate(hass,{'action':'apply','plan_id':'req'})
  manager.execute.assert_not_awaited()
  await m.migrate(hass,{'action':'rollback','plan_id':'req','confirm':True});manager.execute.assert_awaited_once_with('req',undo=True)
if __name__=='__main__':unittest.main()
