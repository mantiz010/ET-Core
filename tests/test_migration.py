import importlib.util,sys,unittest
from copy import deepcopy
from pathlib import Path
spec=importlib.util.spec_from_file_location('migration_target',Path(__file__).parents[1]/'homeassistant/custom_components/etcore/migration.py');m=importlib.util.module_from_spec(spec);sys.modules[spec.name]=m;spec.loader.exec_module(m)
class Registry:
 def __init__(self):
  self.rows={e:{'entity_id':e,'platform':p,'unique_id':u,'id':u,'disabled_by':None} for e,p,u in [('sensor.old','mqtt','source'),('sensor.new','etcore','destination')]};self.fail=None
 def snapshot(self,e):return deepcopy(self.rows.get(e))
 def update(self,e,**changes):
  if e==self.fail:raise RuntimeError('Injected registry failure')
  target=changes.pop('new_entity_id',e)
  if target!=e and target in self.rows:raise ValueError('Conflict')
  self.rows[target]={**self.rows.pop(e),**changes,'entity_id':target}
class MigrationTests(unittest.TestCase):
 def test_preserves_target_name_and_both_integration_identities(self):
  r=Registry();before=deepcopy(r.rows);p=m.plan(r,'sensor.old','sensor.new');m.apply(r,p)
  self.assertEqual(r.rows['sensor.old']['unique_id'],'destination');self.assertEqual(r.rows[p.backup]['unique_id'],'source');self.assertEqual(r.rows[p.backup]['disabled_by'],'user')
  m.rollback(r,p);self.assertEqual(r.rows,before)
 def test_stale_plan_rejected_before_any_mutation(self):
  r=Registry();p=m.plan(r,'sensor.old','sensor.new');r.rows['sensor.new']['name']='Changed';before=deepcopy(r.rows)
  with self.assertRaises(ValueError):m.apply(r,p)
  self.assertEqual(r.rows,before)
 def test_partial_handover_failure_rolls_back(self):
  r=Registry();before=deepcopy(r.rows);p=m.plan(r,'sensor.old','sensor.new');r.fail='sensor.new'
  with self.assertRaises(RuntimeError):m.apply(r,p)
  self.assertEqual(r.rows,before)
 def test_post_handover_edits_are_not_overwritten_by_rollback(self):
  r=Registry();p=m.plan(r,'sensor.old','sensor.new');m.apply(r,p);r.rows['sensor.old']['name']='User edit';before=deepcopy(r.rows)
  with self.assertRaises(ValueError):m.rollback(r,p)
  self.assertEqual(r.rows,before)
 def test_backup_conflict_fails_closed(self):
  r=Registry();r.rows['sensor.old_mqtt_backup']={'entity_id':'sensor.old_mqtt_backup'}
  with self.assertRaises(ValueError):m.plan(r,'sensor.old','sensor.new')
if __name__=='__main__':unittest.main()
