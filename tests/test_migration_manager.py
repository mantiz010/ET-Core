import importlib,sys,types,unittest
from copy import deepcopy
from pathlib import Path
from test_migration import Registry
pkg=types.ModuleType('manager_target');pkg.__path__=[str(Path(__file__).parents[1]/'homeassistant/custom_components/etcore')];sys.modules[pkg.__name__]=pkg
m=importlib.import_module(pkg.__name__+'.migration_manager')
class Store:
 def __init__(self):self.saved=[];self.fail=False
 async def async_save(self,data):
  if self.fail:raise OSError('Injected storage failure')
  self.saved.append(deepcopy(data))
class ManagerTests(unittest.IsolatedAsyncioTestCase):
 async def test_explicit_apply_and_rollback_are_journalled(self):
  r=Registry();before=deepcopy(r.rows);store=Store();manager=m.MigrationManager(r,store)
  identifier,record=await manager.prepare('sensor.old','sensor.new');self.assertEqual(r.rows,before)
  await manager.execute(identifier);self.assertEqual(manager.records[identifier]['phase'],'applied')
  self.assertTrue(any(rows[identifier]['phase']=='applying' for rows in store.saved))
  await manager.execute(identifier,undo=True);self.assertEqual(r.rows,before)
  self.assertEqual(manager.records[identifier]['phase'],'rolled_back')
 async def test_storage_failure_prevents_registry_changes(self):
  r=Registry();before=deepcopy(r.rows);store=Store();manager=m.MigrationManager(r,store);identifier,_=await manager.prepare('sensor.old','sensor.new');store.fail=True
  with self.assertRaises(OSError):await manager.execute(identifier)
  self.assertEqual(r.rows,before);self.assertEqual(manager.records[identifier]['phase'],'review')
 async def test_interrupted_plan_cannot_silently_retry(self):
  manager=m.MigrationManager(Registry(),Store());identifier,_=await manager.prepare('sensor.old','sensor.new');manager.records[identifier]['phase']='applying'
  with self.assertRaises(ValueError):await manager.execute(identifier)
 async def test_unverified_recorder_history_guard_prevents_mutation(self):
  r=Registry();r.requires_recorder_guard=True;before=deepcopy(r.rows);manager=m.MigrationManager(r,Store());identifier,_=await manager.prepare('sensor.old','sensor.new')
  with self.assertRaisesRegex(ValueError,'Recorder history'):await manager.execute(identifier)
  self.assertEqual(r.rows,before);self.assertEqual(manager.records[identifier]['phase'],'review')
if __name__=='__main__':unittest.main()
