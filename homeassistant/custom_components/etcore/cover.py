"""Capability-gated native covers, position 0 closed to 100 open."""
from homeassistant.components.cover import CoverEntity,CoverEntityFeature as F
from homeassistant.exceptions import HomeAssistantError
from .native_entity import NativeEntity,setup_native

async def async_setup_entry(hass,entry,async_add_entities):
    await setup_native(hass,entry,async_add_entities,EtCoreCover)

class EtCoreCover(NativeEntity,CoverEntity):
    DOMAIN='cover'
    CLASS='cover.position'
    @property
    def supported_features(self):
        return sum((flag for cap,flag in [('open',F.OPEN),('close',F.CLOSE),('stop',F.STOP),('position',F.SET_POSITION)] if cap in self.capabilities),F(0))
    @property
    def current_cover_position(self):return self.values.get('position')
    @property
    def is_closed(self):
        state=self.values.get('state')
        if state in {'closed','open'}:return state=='closed'
        pos=self.current_cover_position
        return pos==0 if pos is not None else None
    @property
    def is_opening(self):return self.values.get('state')=='opening'
    @property
    def is_closing(self):return self.values.get('state')=='closing'
    def apply_state(self,payload):
        pos=payload.get('position')
        if 'position' in payload and (pos is None or type(pos) is int and 0<=pos<=100):self.values['position']=pos
        state=payload.get('state')
        if 'state' in payload and (state is None or isinstance(state,str) and state in {'open','closed','opening','closing','stopped'}):self.values['state']=state
    async def async_open_cover(self,**kwargs):self.send('open',{'op':'open'})
    async def async_close_cover(self,**kwargs):self.send('close',{'op':'close'})
    async def async_stop_cover(self,**kwargs):self.send('stop',{'op':'stop'})
    async def async_set_cover_position(self,**kwargs):
        value=kwargs.get('position')
        if type(value) is not int or not 0<=value<=100:raise HomeAssistantError('Position must be an integer between 0 and 100')
        self.send('position',{'op':'position','position':value})
