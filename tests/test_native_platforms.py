import importlib,sys,types,unittest
from pathlib import Path
from homeassistant.exceptions import HomeAssistantError
pkg=types.ModuleType('native_platform_target');pkg.__path__=[str(Path(__file__).parents[1]/'homeassistant/custom_components/etcore')];sys.modules[pkg.__name__]=pkg
Button=importlib.import_module(pkg.__name__+'.button').EtCoreButton
Select=importlib.import_module(pkg.__name__+'.select').EtCoreSelect
Text=importlib.import_module(pkg.__name__+'.text').EtCoreText
Cover=importlib.import_module(pkg.__name__+'.cover').EtCoreCover
Lock=importlib.import_module(pkg.__name__+'.lock').EtCoreLock
Climate=importlib.import_module(pkg.__name__+'.climate').EtCoreClimate
class Hub:
 def __init__(self):self.devices={'test':{'online':True}};self.sent=[]
 def send_command(self,*args):self.sent.append(args)
class NativeTests(unittest.IsolatedAsyncioTestCase):
 def setUp(self):self.h=Hub()
 def entity(self,cls,**metadata):return cls(self.h,'test',{'name':'Generic test','hello':metadata})
 async def test_button_capability_and_availability_gate(self):
  e=self.entity(Button,capabilities=['press']);await e.async_press();self.assertEqual(self.h.sent[-1][2],{'op':'press'})
  self.h.devices['test']['online']=False
  with self.assertRaises(HomeAssistantError):await e.async_press()
 async def test_select_waits_for_report_and_rejects_unknown_options(self):
  e=self.entity(Select,capabilities=['select'],options=['low','high']);e.apply_state({'option':'low'});await e.async_select_option('high');self.assertEqual(e.current_option,'low')
  e.apply_state({'option':'high'});self.assertEqual(e.current_option,'high')
  with self.assertRaises(HomeAssistantError):await e.async_select_option('invalid')
  e.configure({'capabilities':['select'],'options':['off']});self.assertIsNone(e.current_option)
 async def test_invalid_select_metadata_cannot_enable_commands(self):
  e=self.entity(Select,capabilities=['select'],options=['same','same'])
  with self.assertRaises(HomeAssistantError):await e.async_select_option('same')
 async def test_text_bounds_unicode_and_reported_state(self):
  e=self.entity(Text,capabilities=['set_value'],min_length=2,max_length=4);await e.async_set_value('abcd');self.assertIsNone(e.native_value)
  e.apply_state({'value':'abcd'});self.assertEqual(e.native_value,'abcd');e.apply_state({'value':None});self.assertIsNone(e.native_value)
  for bad in ['a','abcde','a\n',None]:
   with self.assertRaises(HomeAssistantError):await e.async_set_value(bad)
 async def test_unadvertised_command_rejected(self):
  e=self.entity(Text)
  with self.assertRaises(HomeAssistantError):await e.async_set_value('test')
 async def test_cover_position_bounds_and_authoritative_state(self):
  e=self.entity(Cover,capabilities=['open','close','stop','position']);self.assertIsNone(e.is_closed);await e.async_close_cover();self.assertIsNone(e.is_closed)
  for bad in [True,-1,101,1.5]:
   with self.assertRaises(HomeAssistantError):await e.async_set_cover_position(position=bad)
  e.apply_state({'position':0,'state':'closed'});self.assertTrue(e.is_closed);await e.async_open_cover();self.assertTrue(e.is_closed)
 async def test_lock_never_optimistically_reports_locked(self):
  e=self.entity(Lock,capabilities=['lock','unlock']);await e.async_lock();self.assertIsNone(e.is_locked);e.apply_state({'state':'locked'});self.assertTrue(e.is_locked);await e.async_unlock();self.assertTrue(e.is_locked)
  with self.assertRaises(HomeAssistantError):await e.async_open()
  with self.assertRaises(HomeAssistantError):await e.async_unlock(code='1234')
  e.apply_state({'state':'jammed'});self.assertTrue(e.is_jammed);self.assertIsNone(e.is_locked)
 async def test_climate_validates_metadata_limits_and_reported_state(self):
  e=self.entity(Climate,capabilities=['temperature','hvac_mode'],hvac_modes=['off','heat'],min_temp=5,max_temp=35,temp_step=.5,temperature_unit='C')
  self.assertTrue(e.available);await e.async_set_temperature(temperature=22);self.assertIsNone(e.native_target_temperature)
  e.apply_state({'target_temperature':22,'current_temperature':19,'hvac_mode':'heat'});self.assertEqual(e.native_target_temperature,22);await e.async_set_hvac_mode('off');self.assertEqual(e.hvac_mode,'heat')
  for bad in [True,float('nan'),4,36]:
   with self.assertRaises(HomeAssistantError):await e.async_set_temperature(temperature=bad)
  with self.assertRaises(HomeAssistantError):await e.async_set_hvac_mode('cool')
 async def test_climate_invalid_metadata_disables_control(self):
  e=self.entity(Climate,capabilities=['temperature']);self.assertFalse(e.available)
  with self.assertRaises(HomeAssistantError):await e.async_set_temperature(temperature=20)
 async def test_setup_discovers_once_clears_reboot_state_and_unsubscribes(self):
  from types import SimpleNamespace
  from unittest.mock import MagicMock
  listeners=[];statuses=[];removals=[];unloads=[];added=[]
  h=self.h
  h.devices['test'].update({'name':'Test','class':'select.option','boot':'one','hello':{'capabilities':['select'],'options':['a','b']},'state':{'option':'a'}})
  def register(collection,cb):
   collection.append(cb)
   return lambda:collection.remove(cb)
  h.register_listener=lambda cb:register(listeners,cb)
  h.register_status_listener=lambda cb:register(statuses,cb)
  h.register_removed_listener=lambda cb:register(removals,cb)
  entry=SimpleNamespace(entry_id='offline',async_on_unload=unloads.append)
  hass=SimpleNamespace(data={'etcore':{'offline':h}})
  module=importlib.import_module(pkg.__name__+'.select')
  await module.async_setup_entry(hass,entry,lambda entities:added.extend(entities))
  self.assertEqual(len(added),1);entity=added[0];self.assertEqual(entity.current_option,'a')
  entity.hass=MagicMock();entity.async_write_ha_state=MagicMock()
  receive=listeners[0];receive({'id':'test','class':'select.option','type':'hello'})
  self.assertEqual(len(added),1)
  h.devices['test']['boot']='two';receive({'id':'test','class':'select.option','type':'hello'});self.assertIsNone(entity.current_option)
  receive({'id':'test','class':'select.option','type':'state','payload':{'option':'b'}});self.assertEqual(entity.current_option,'b')
  unloads[0]();self.assertEqual((listeners,statuses,removals),([],[],[]))
  receive({'id':'test','class':'select.option','type':'hello'});self.assertEqual(len(added),1)
 async def test_firmware_tracking_requires_encrypted_messages(self):
  from types import SimpleNamespace
  HubClass=importlib.import_module(pkg.__name__+'.hub').EtCoreHub
  hub=HubClass(SimpleNamespace(),{'psk_hex':'aa'*32});hub._devices['device']={'boot':'boot1'}
  msg={'id':'device','type':'hello','payload':{'fw':'1.0','ota':{'ready':True}}}
  hub._track_firmware(msg);self.assertNotIn('device',hub.firmware)
  hub._track_firmware({**msg,'_encrypted':True});tracker=hub.firmware['device'];self.assertEqual(tracker.current_version,'1.0');self.assertTrue(tracker.ota_ready)
  tracker.begin('request1','1.1','b'*64)
  hub._track_firmware({'id':'device','_encrypted':True,'type':'state','payload':{'kind':'ota_status','request_id':'wrong','phase':'installing','progress':90}});self.assertEqual(tracker.progress,0)
  hub._devices['device']['boot']='boot2';hub._track_firmware({**msg,'_encrypted':True,'payload':{'fw':'1.1','ota':{'ready':True}}});self.assertEqual(tracker.phase,'succeeded')
 async def test_diagnostics_distinguish_transport_and_order_command_results(self):
  from types import SimpleNamespace
  HubClass=importlib.import_module(pkg.__name__+'.hub').EtCoreHub
  hub=HubClass(SimpleNamespace(),{'psk_hex':'aa'*32});hub._devices['test']={'id':'test','online':True,'hello':{}}
  hub._record_command_result('test',2,False)
  self.assertEqual(hub.get_diag_snapshot()['devices'][0]['health_reason'],'command_failed')
  hub._record_command_result('test',3,True);hub._record_command_result('test',1,False)
  self.assertEqual(hub.get_diag_snapshot()['devices'][0]['health_reason'],'online')
  hub._devices['test']['online']=False
  self.assertEqual(hub.get_diag_snapshot()['devices'][0]['health_reason'],'transport_offline')
if __name__=='__main__':unittest.main()
