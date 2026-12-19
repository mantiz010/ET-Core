"""HA registry adapter and durable reviewed migration transactions."""
import asyncio
from dataclasses import asdict
from copy import deepcopy
import uuid
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.storage import Store
from .migration import MigrationPlan,plan,apply,rollback


class HARegistry:
    requires_recorder_guard = True
    FIELDS=('id','entity_id','unique_id','platform','config_entry_id','device_id',
            'name','icon','area_id','disabled_by','hidden_by','original_name')
    def __init__(self,registry):self.registry=registry
    def snapshot(self,entity_id):
        entry=self.registry.async_get(entity_id)
        if entry is None:return None
        return {field:getattr(entry,field,None) for field in self.FIELDS}
    def update(self,entity_id,**changes):
        if 'disabled_by' in changes and changes['disabled_by'] is not None:
            changes['disabled_by']=er.RegistryEntryDisabler(changes['disabled_by'])
        self.registry.async_update_entity(entity_id,**changes)


class MigrationManager:
    MAX_PLANS=32
    def __init__(self,registry,store):
        self.registry,self.store=registry,store
        self.records={};self.lock=asyncio.Lock();self.history=None
    @classmethod
    async def create(cls,hass):
        manager=cls(HARegistry(er.async_get(hass)),Store(hass,1,'etcore_migrations'))
        if 'recorder' in hass.config.components:
            from .recorder_history import RecorderHistory
            manager.history=RecorderHistory(hass)
        saved=await manager.store.async_load()
        if saved:
            if not isinstance(saved,dict) or len(saved)>cls.MAX_PLANS:raise ValueError('Invalid migration journal')
            for record in saved.values():
                MigrationPlan(**record['plan'])
                if record['phase'] not in {'review','applying','applied','rolling_back','rolled_back','failed'}:raise ValueError('Invalid journal phase')
            manager.records=deepcopy(saved)
        return manager
    async def save(self):await self.store.async_save(deepcopy(self.records))
    async def prepare(self,original,candidate):
        async with self.lock:
            if len(self.records)>=self.MAX_PLANS:raise ValueError('Migration journal is full; archive reviewed records first')
            migration=plan(self.registry,original,candidate);identifier=uuid.uuid4().hex
            anchor=await self.history.snapshot(original) if self.history is not None else None
            self.records[identifier]={'plan':asdict(migration),'phase':'review'}
            if anchor is not None:self.records[identifier]['history_anchor']=anchor
            try:await self.save()
            except Exception:self.records.pop(identifier,None);raise
            return identifier,deepcopy(self.records[identifier])
    async def execute(self,identifier,*,undo=False):
        async with self.lock:
            record=self.records.get(identifier)
            if record is None:raise ValueError('Unknown migration plan')
            required='applied' if undo else 'review'
            if record['phase']!=required:raise ValueError('Plan requires manual review before this operation')
            migration=MigrationPlan(**record['plan'])
            if getattr(self.registry,'requires_recorder_guard',False) and self.history is None:
                raise ValueError('Recorder history preservation is not yet verified; apply remains disabled in this development candidate')
            record['phase']='rolling_back' if undo else 'applying'
            # Persist before mutating the registry. Interrupted transactions stay
            # visible for review, never silently retried after a restart.
            try:await self.save()
            except Exception:record['phase']=required;raise
            try:
                (rollback if undo else apply)(self.registry,migration)
                if self.history is not None:
                    archive=migration.original.split('.')[0]+'.etcore_history_'+identifier+('_rollback' if undo else '')
                    record['history_moves']=await self.history.restore(migration.original,record['history_anchor'],archive)
            except Exception:
                record['phase']='failed';await self.save();raise
            record['phase']='rolled_back' if undo else 'applied'
            await self.save()
            return deepcopy(record)
