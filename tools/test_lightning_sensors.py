import ast,asyncio,types,unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1] / 'homeassistant/custom_components/etcore'
class Enums:
 def __getattr__(self,n):return n.lower()
class Entity:
 hass=None
 def async_write_ha_state(self):pass
class Hub:
 def __init__(self):self.devices={'c6':{'name':'Lightning','online':True},'pir':{'name':'PIR','online':True}};self.listeners=[];self.status=[];self.removed=[]
 def register_listener(self,c):self.listeners.append(c)
 def register_status_listener(self,c):self.status.append(c)
 def register_removed_listener(self,c):self.removed.append(c)
def load(name):
 tree=ast.parse((ROOT/(name+'.py')).read_text());nodes=[ast.ImportFrom(module='__future__',names=[ast.alias(name='annotations')],level=0)]
 for n in tree.body:
  if isinstance(n,(ast.Assign,ast.AnnAssign,ast.FunctionDef,ast.AsyncFunctionDef,ast.ClassDef)):nodes.append(n)
 ns={'SensorEntity':Entity,'SensorDeviceClass':Enums(),'SensorStateClass':Enums(),'BinarySensorEntity':Entity,'BinarySensorDeviceClass':Enums(),'DOMAIN':'etcore','callback':lambda x:x}
 # Platform files import gateway helpers inside async_setup_entry (from .bridge,
 # from .hydro_bucket). Run them in a stub package whose helpers add nothing.
 import sys
 pkg=types.ModuleType('etcore_stub');pkg.__path__=[];sys.modules['etcore_stub']=pkg
 for mod,fn in (('bridge','setup_bridge_platform'),('hydro_bucket','setup_bucket_sensors')):
  m=types.ModuleType('etcore_stub.'+mod);setattr(m,fn,lambda *a,**k:None);sys.modules['etcore_stub.'+mod]=m
 ns.update(__name__='etcore_stub.'+name,__package__='etcore_stub')
 exec(compile(ast.fix_missing_locations(ast.Module(body=nodes,type_ignores=[])),name,'exec'),ns);return ns
class LightningTests(unittest.IsolatedAsyncioTestCase):
 async def setup_platform(self,name):
  ns=load(name);hub=Hub();entities=[];hass=types.SimpleNamespace(data={'etcore':{'entry':hub}});entry=types.SimpleNamespace(entry_id='entry');await ns['async_setup_entry'](hass,entry,entities.extend);return hub,entities
 async def test_count_metadata_and_unknown_distance(self):
  h,entities=await self.setup_platform('sensor');cb=h.listeners[0];cb({'id':'c6','class':'sensor.lightning','type':'state','payload':{'strikes_total':703,'storm_distance_km':5,'lightning_detected':True,'lightning_energy':0}})
  byid={e._attr_unique_id:e for e in entities};counter=byid['etcore_c6_strikes_total'];self.assertEqual(counter._attr_state_class,'total_increasing');self.assertEqual(counter._attr_native_unit_of_measurement,'events');self.assertEqual(counter._attr_native_value,703)
  self.assertNotIn('etcore_c6_lightning_detected',byid);distance=byid['etcore_c6_storm_distance_km'];self.assertEqual(distance._attr_native_unit_of_measurement,'km');cb({'id':'c6','class':'sensor.lightning','type':'state','payload':{'storm_distance_km':None}});self.assertIsNone(distance._attr_native_value)
 async def test_lightning_alarm_and_legacy_binary_identity(self):
  h,entities=await self.setup_platform('binary_sensor');cb=h.listeners[0]
  cb({'id':'c6','class':'sensor.lightning','type':'state','payload':{'lightning_detected':True}});self.assertEqual(len(entities),1);self.assertEqual(entities[0]._attr_unique_id,'etcore_c6_lightning_detected');self.assertTrue(entities[0]._attr_is_on)
  cb({'id':'c6','class':'sensor.lightning','type':'state','payload':{'lightning_detected':False}});self.assertFalse(entities[0]._attr_is_on)
  cb({'id':'c6','class':'sensor.lightning','type':'state','payload':{'lightning_detected':None}});self.assertIsNone(entities[0]._attr_is_on)
  cb({'id':'pir','class':'binary_sensor.motion','type':'state','payload':{'on':True}});self.assertEqual(entities[1]._attr_unique_id,'etcore_pir_binary');self.assertTrue(entities[1]._attr_is_on)
  h.devices['c6']['online']=False;self.assertFalse(entities[0].available);self.assertTrue(entities[1].available)
 async def test_binary_type_validation_and_device_removal(self):
  h,entities=await self.setup_platform('binary_sensor');cb=h.listeners[0]
  cb({'id':'c6','class':'sensor.lightning','type':'state','payload':{'lightning_detected':'false'}});self.assertEqual(entities,[])
  cb({'id':'c6','class':'sensor.lightning','type':'state','payload':{'lightning_detected':False}});h.removed[0]('c6');cb({'id':'c6','class':'sensor.lightning','type':'state','payload':{'lightning_detected':True}});self.assertEqual(len(entities),2);self.assertEqual(entities[0]._attr_unique_id,entities[1]._attr_unique_id)
if __name__=='__main__':unittest.main()
