"""Recorder-thread history anchoring for reviewed entity migrations."""
import asyncio
from sqlalchemy import select,or_
from homeassistant.helpers.recorder import get_instance,session_scope
from homeassistant.components.recorder.db_schema import StatesMeta,StatisticsMeta
from homeassistant.components.recorder.tasks import RecorderTask
from .history_plan import preserve_canonical


class HistoryJob(RecorderTask):
    def __init__(self,callback,loop,future):self.callback,self.loop,self.future=callback,loop,future
    def run(self,instance):
        try:result=self.callback(instance)
        except Exception as exc:self.loop.call_soon_threadsafe(self.finish,None,exc)
        else:self.loop.call_soon_threadsafe(self.finish,result,None)
    def finish(self,result,error):
        if self.future.done():return
        if error is not None:self.future.set_exception(error)
        else:self.future.set_result(result)


class RecorderHistory:
    def __init__(self,hass):self.hass,self.instance=hass,get_instance(hass)
    async def job(self,callback):
        future=self.hass.loop.create_future()
        self.instance.queue_task(HistoryJob(callback,self.hass.loop,future))
        # Do not cancel a queued recorder operation on timeout. Its journal stays
        # in progress and requires review rather than an unsafe automatic retry.
        return await asyncio.wait_for(asyncio.shield(future),30)
    async def snapshot(self,canonical):
        await self.instance.async_block_till_done()
        def read(instance):
            with session_scope(session=instance.get_session()) as session:
                return {'state_id':session.scalar(select(StatesMeta.metadata_id).where(StatesMeta.entity_id==canonical)),
                        'statistic_id':session.scalar(select(StatisticsMeta.id).where(StatisticsMeta.statistic_id==canonical))}
        return await self.job(read)
    async def restore(self,canonical,anchor,archive):
        # Registry event callbacks enqueue recorder renames in the next loop turn.
        await asyncio.sleep(0)
        await self.instance.async_block_till_done()
        def rotate(instance):
            result={}
            with session_scope(session=instance.get_session()) as session:
                for kind,model,id_column,name_column,anchor_key in [
                    ('states',StatesMeta,StatesMeta.metadata_id,StatesMeta.entity_id,'state_id'),
                    ('statistics',StatisticsMeta,StatisticsMeta.id,StatisticsMeta.statistic_id,'statistic_id')]:
                    metadata_id=anchor.get(anchor_key)
                    if metadata_id is None:
                        result[kind]=[];continue
                    rows=session.execute(select(name_column,id_column).where(or_(id_column==metadata_id,name_column.in_([canonical,archive])))).all()
                    moves=preserve_canonical(dict(rows),canonical,metadata_id,archive)
                    for source,target in moves:
                        if kind=='states':
                            if not instance.states_meta_manager.update_metadata(session,source,target):raise ValueError('History name conflict')
                        else:
                            item=session.get(StatisticsMeta,metadata_id if source!=canonical else dict(rows)[source])
                            if item is None:raise ValueError('Statistics metadata disappeared')
                            instance.statistics_meta_manager.update_statistic_id(session,item.source,source,target)
                    session.flush()
                    current=session.scalar(select(id_column).where(name_column==canonical))
                    if current!=metadata_id:raise ValueError('Canonical history identity verification failed')
                    result[kind]=moves
            return result
        return await self.job(rotate)
