"""Native lock contract without PIN transport; only reported state is trusted."""
from homeassistant.components.lock import LockEntity,LockEntityFeature as F
from homeassistant.exceptions import HomeAssistantError
from .native_entity import NativeEntity,setup_native

async def async_setup_entry(hass,entry,async_add_entities):
    await setup_native(hass,entry,async_add_entities,EtCoreLock)

class EtCoreLock(NativeEntity,LockEntity):
    DOMAIN='lock'
    CLASS='lock.door'
    @property
    def supported_features(self):return F.OPEN if 'open' in self.capabilities else F(0)
    @property
    def is_locked(self):
        value=self.values.get('state')
        return value=='locked' if value in {'locked','unlocked','open'} else None
    @property
    def is_locking(self):return self.values.get('state')=='locking'
    @property
    def is_unlocking(self):return self.values.get('state')=='unlocking'
    @property
    def is_jammed(self):return self.values.get('state')=='jammed'
    def apply_state(self,payload):
        value=payload.get('state')
        if 'state' in payload and (value is None or isinstance(value,str) and value in {'locked','unlocked','locking','unlocking','jammed','open'}):self.values['state']=value
    def command(self,op,kwargs):
        if kwargs.get('code') is not None:raise HomeAssistantError('This lock contract does not transport access codes')
        self.send(op,{'op':op})
    async def async_lock(self,**kwargs):self.command('lock',kwargs)
    async def async_unlock(self,**kwargs):self.command('unlock',kwargs)
    async def async_open(self,**kwargs):self.command('open',kwargs)
