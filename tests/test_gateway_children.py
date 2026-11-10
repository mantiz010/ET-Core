import importlib,sys,types,unittest
from pathlib import Path
pkg=types.ModuleType('gateway_model_target');pkg.__path__=[str(Path(__file__).parents[1]/'homeassistant/custom_components/etcore')];sys.modules[pkg.__name__]=pkg
m=importlib.import_module(pkg.__name__+'.gateway_children')
class GatewayTests(unittest.TestCase):
 def setUp(self):self.registry=m.Children('gateway1')
 def discover(self,id='child1'):return self.registry.discover({'id':id,'name':'Test child','class':'sensor.temperature','stale_after':10})
 def test_independent_child_freshness(self):
  a,b=self.discover(),self.discover('child2');self.registry.report('child1',{'temperature':20},0);self.registry.report('child2',{'temperature':21},8)
  self.assertFalse(a.status(11,True).available);self.assertTrue(b.status(11,True).available)
  self.assertFalse(b.status(11,False).available)
 def test_metadata_and_parent_lease_cannot_refresh_readings(self):
  a=self.discover();self.registry.report('child1',{'temperature':20},0);self.discover();self.assertEqual(a.last_reading,0);self.assertFalse(a.status(10,True).available)
 def test_identity_collision_prevention(self):self.assertNotEqual(m.identity('a_b','c'),m.identity('a','b_c'))
 def test_rejected_report_does_not_corrupt_good_state(self):
  a=self.discover();self.registry.report('child1',{'temperature':20},5)
  for values in [{'temperature':float('nan')},{'temperature':{}},{'temperature':10**1000}]:
   with self.assertRaises(ValueError):self.registry.report('child1',values,6)
  self.assertEqual(a.values,{'temperature':20});self.assertEqual(a.last_reading,5)
 def test_bounded_registry_and_class_immutability(self):
  self.discover()
  with self.assertRaises(ValueError):self.registry.discover({'id':'child1','name':'Changed','class':'lock.door','stale_after':10})
  for n in range(1,64):self.discover('node'+str(n))
  with self.assertRaises(ValueError):self.discover('overflow')
if __name__=='__main__':unittest.main()
