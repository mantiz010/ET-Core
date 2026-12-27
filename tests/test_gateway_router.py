import importlib,sys,types,unittest
from pathlib import Path
from types import SimpleNamespace
pkg=types.ModuleType('router_target');pkg.__path__=[str(Path(__file__).parents[1]/'homeassistant/custom_components/etcore')];sys.modules[pkg.__name__]=pkg
m=importlib.import_module(pkg.__name__+'.gateway_router')
class RouterTests(unittest.TestCase):
 def setUp(self):
  self.now=0;self.events=[];self.sent=[];self.parent=SimpleNamespace(psk_hex='test-only',devices={'parent':{'online':True,'boot':'one'}},send_command=lambda *a:self.sent.append(a));self.r=m.GatewayRouter(self.parent,self.events.append,lambda:self.now)
 def receive(self,payload):self.r.receive({'id':'parent','class':'bridge.gateway','type':'state','payload':payload})
 def discover(self):self.receive({'kind':'child_hello','child':{'id':'child','name':'Synthetic child','class':'select.option','stale_after':10,'capabilities':['select'],'options':['a','b']}})
 def test_discovery_routing_and_independent_expiry(self):
  self.discover();uid=next(iter(self.r.devices));self.assertFalse(self.r.devices[uid]['online'])
  self.receive({'kind':'child_state','child_id':'child','values':{'option':'a'}});self.r.send_command(uid,'select.option',{'op':'select','option':'b'});self.assertEqual(self.sent[0][0],'parent');self.assertEqual(self.sent[0][2]['child_id'],'child')
  self.now=5;self.receive({'kind':'child_state','child_id':'child','values':{'option':'b'}});self.assertEqual(self.r.devices[uid]['state'],{'option':'b'})
  self.now=15;self.assertEqual(self.r.refresh(),[uid]);self.assertFalse(self.r.devices[uid]['online'])
 def test_reject_plaintext_parent_and_undiscovered_reports(self):
  self.parent.psk_hex='';self.discover();self.assertFalse(self.r.devices)
  self.parent.psk_hex='test';self.receive({'kind':'child_state','child_id':'unknown','values':{'x':1}});self.assertFalse(self.r.devices)
 def test_parent_reboot_invalidates_cached_child_and_requires_fresh_report(self):
  self.discover();self.receive({'kind':'child_state','child_id':'child','values':{'option':'low'}});uid=next(iter(self.r.devices));self.parent.devices['parent']['boot']='two';self.r.refresh();self.assertFalse(self.r.devices[uid]['online']);self.assertEqual(self.r.devices[uid]['state'],{})
  self.receive({'kind':'child_state','child_id':'child','values':{'option':'high'}});self.assertTrue(self.r.devices[uid]['online'])
 def test_removing_gateway_removes_children_and_routes(self):
  self.discover();uid=next(iter(self.r.devices));self.assertEqual(self.r.forget_gateway('parent'),[uid]);self.assertFalse(self.r.devices);self.assertFalse(self.r.routes);self.assertFalse(self.r.registries)
if __name__=='__main__':unittest.main()
