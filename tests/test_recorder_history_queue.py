import asyncio,importlib,sys,types,unittest,threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from sqlalchemy import create_engine,select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool
from homeassistant.components.recorder.db_schema import StatesMeta,StatisticsMeta,SCHEMA_VERSION
from homeassistant.components.recorder.table_managers.statistics_meta import StatisticsMetaManager
from test_history_plan import OfflineMetaManager
from test_migration import Registry
from test_migration_manager import Store
pkg=types.ModuleType('queued_history_target');pkg.__path__=[str(Path(__file__).parents[1]/'homeassistant/custom_components/etcore')];sys.modules[pkg.__name__]=pkg
m=importlib.import_module(pkg.__name__+'.recorder_history');manager_module=importlib.import_module(pkg.__name__+'.migration_manager')
class Recorder:
 def __init__(self,engine):
  self.engine=engine;self.pool=ThreadPoolExecutor(max_workers=1);self.thread_id=None;self.schema_version=SCHEMA_VERSION;self.states_meta_manager=OfflineMetaManager(self);self.statistics_meta_manager=StatisticsMetaManager(self)
 def get_session(self):return Session(self.engine)
 def queue_task(self,task):
  def run():self.thread_id=threading.get_ident();task.run(self)
  self.pool.submit(run)
 async def async_block_till_done(self):await asyncio.get_running_loop().run_in_executor(self.pool,lambda:None)
class Rename:
 def __init__(self,source,target):self.source,self.target=source,target
 def run(self,instance):
  with instance.get_session() as session:
   instance.states_meta_manager.update_metadata(session,self.source,self.target)
   instance.statistics_meta_manager.update_statistic_id(session,'recorder',self.source,self.target)
   session.commit()
class QueueTests(unittest.IsolatedAsyncioTestCase):
 async def test_manager_preserves_state_and_statistics_through_queued_apply_rollback(self):
  engine=create_engine('sqlite://',connect_args={'check_same_thread':False},poolclass=StaticPool)
  StatesMeta.__table__.create(engine);StatisticsMeta.__table__.create(engine)
  with Session(engine) as session:
   for number,name in [(1,'sensor.old'),(2,'sensor.new')]:
    session.add(StatesMeta(metadata_id=number,entity_id=name));session.add(StatisticsMeta(id=number,statistic_id=name,source='recorder',has_mean=True,has_sum=False,mean_type=1))
   session.commit()
  recorder=Recorder(engine);hass=SimpleNamespace(loop=asyncio.get_running_loop())
  try:
   with patch.object(m,'get_instance',return_value=recorder):history=m.RecorderHistory(hass)
   registry=Registry();update=registry.update
   def rename(entity_id,**changes):
    update(entity_id,**changes)
    if 'new_entity_id' in changes:recorder.queue_task(Rename(entity_id,changes['new_entity_id']))
   registry.update=rename
   manager=manager_module.MigrationManager(registry,Store());manager.history=history
   plan_id,_=await manager.prepare('sensor.old','sensor.new')
   await manager.execute(plan_id)
   self.assertEqual((await history.snapshot('sensor.old')),{'state_id':1,'statistic_id':1})
   self.assertEqual(registry.snapshot('sensor.old')['unique_id'],'destination')
   await manager.execute(plan_id,undo=True)
   self.assertEqual((await history.snapshot('sensor.old')),{'state_id':1,'statistic_id':1})
   self.assertEqual(registry.snapshot('sensor.old')['unique_id'],'source')
   with Session(engine) as session:
    self.assertEqual(len(session.execute(select(StatesMeta)).all()),2)
    self.assertEqual(len(session.execute(select(StatisticsMeta)).all()),2)
  finally:recorder.pool.shutdown();engine.dispose()
if __name__=='__main__':unittest.main()
