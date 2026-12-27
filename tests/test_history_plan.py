import importlib.util,sys,unittest,threading
from types import SimpleNamespace
from pathlib import Path
from sqlalchemy import create_engine,select
from sqlalchemy.orm import Session
from homeassistant.components.recorder.db_schema import StatesMeta,StatisticsMeta,SCHEMA_VERSION
from homeassistant.components.recorder.table_managers.statistics_meta import StatisticsMetaManager
from homeassistant.components.recorder.table_managers.states_meta import StatesMetaManager
spec=importlib.util.spec_from_file_location('history_plan_target',Path(__file__).parents[1]/'homeassistant/custom_components/etcore/history_plan.py');m=importlib.util.module_from_spec(spec);sys.modules[spec.name]=m;spec.loader.exec_module(m)
class OfflineMetaManager(StatesMetaManager):
 # Only DB lookup is simplified; actual HA update_metadata executes the rotation.
 def get(self,entity_id,session,from_recorder):return session.scalar(select(StatesMeta.metadata_id).where(StatesMeta.entity_id==entity_id))
class HistoryTests(unittest.TestCase):
 def test_real_sqlite_metadata_rotation_preserves_ids_and_candidate_history(self):
  engine=create_engine('sqlite:///:memory:');StatesMeta.__table__.create(engine)
  manager=OfflineMetaManager(None)
  with Session(engine) as session:
   session.add_all([StatesMeta(entity_id='sensor.original_mqtt_backup',metadata_id=1),StatesMeta(entity_id='sensor.original',metadata_id=2)]);session.commit()
   names=dict(session.execute(select(StatesMeta.entity_id,StatesMeta.metadata_id)).all())
   moves=m.preserve_canonical(names,'sensor.original',1,'sensor.etcore_history_fixture')
   for source,target in moves:self.assertTrue(manager.update_metadata(session,source,target))
   session.commit();after=dict(session.execute(select(StatesMeta.entity_id,StatesMeta.metadata_id)).all())
   self.assertEqual(after,{'sensor.original':1,'sensor.etcore_history_fixture':2})
   self.assertEqual(m.preserve_canonical(after,'sensor.original',1,'sensor.unused'),[])
  engine.dispose()
 def test_reject_conflict_and_missing_history_without_deletion(self):
  with self.assertRaises(ValueError):m.preserve_canonical({'sensor.backup':1,'sensor.archive':2},'sensor.original',1,'sensor.archive')
  with self.assertRaises(ValueError):m.preserve_canonical({},'sensor.original',1,'sensor.archive')
 def test_statistics_rotation_preserves_metadata_ids_and_source(self):
  engine=create_engine('sqlite:///:memory:');StatisticsMeta.__table__.create(engine)
  manager=StatisticsMetaManager(SimpleNamespace(thread_id=threading.get_ident(),schema_version=SCHEMA_VERSION))
  with Session(engine) as session:
   session.add_all([StatisticsMeta(statistic_id='sensor.backup',id=1,source='recorder',has_mean=True,has_sum=False,mean_type=1),StatisticsMeta(statistic_id='sensor.original',id=2,source='recorder',has_mean=True,has_sum=False,mean_type=1)]);session.commit()
   names=dict(session.execute(select(StatisticsMeta.statistic_id,StatisticsMeta.id)).all())
   for source,target in m.preserve_canonical(names,'sensor.original',1,'sensor.archive'):
    manager.update_statistic_id(session,'recorder',source,target)
   session.commit();after=dict(session.execute(select(StatisticsMeta.statistic_id,StatisticsMeta.id)).all())
   self.assertEqual(after,{'sensor.original':1,'sensor.archive':2})
   manager.update_statistic_id(session,'recorder','sensor.original','sensor.candidate');session.commit()
   names=dict(session.execute(select(StatisticsMeta.statistic_id,StatisticsMeta.id)).all())
   for source,target in m.preserve_canonical(names,'sensor.original',1,'sensor.rollback_archive'):
    manager.update_statistic_id(session,'recorder',source,target)
   session.commit();self.assertEqual(session.scalar(select(StatisticsMeta.id).where(StatisticsMeta.statistic_id=='sensor.original')),1)
   self.assertEqual(session.scalar(select(StatisticsMeta.id).where(StatisticsMeta.statistic_id=='sensor.archive')),2)
  engine.dispose()
if __name__=='__main__':unittest.main()
