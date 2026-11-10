"""Common reported-state contract for capability-advertising native entities."""
import json
from homeassistant.core import callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity import Entity
from .const import DOMAIN


class NativeEntity(Entity):
    _attr_should_poll = False
    _attr_has_entity_name = True
    _attr_name = None
    DOMAIN = ''
    CLASS = ''

    def __init__(self, hub, device_id, info):
        self.hub,self.device_id,self.info=hub,device_id,info
        self._attr_unique_id=f'etcore_{device_id}_{self.DOMAIN}'
        self._attr_device_info={'identifiers':{(DOMAIN,device_id)},'name':info.get('name') or device_id}
        self.values={}
        self.boot=info.get('boot')
        self.configure(info.get('hello') or {})

    def configure(self, hello):
        caps=hello.get('capabilities')
        self.capabilities=frozenset(caps) if isinstance(caps,list) and len(caps)<=32 and all(isinstance(c,str) for c in caps) else frozenset()

    @property
    def available(self):
        return bool(self.hub.devices.get(self.device_id,{}).get('online'))

    def apply_state(self, payload):
        self.values.update(payload)

    def send(self, capability, payload):
        if not self.available:raise HomeAssistantError('ET-Core device is offline')
        if capability not in self.capabilities:raise HomeAssistantError('Device does not advertise this operation')
        if len(json.dumps(payload,separators=(',',':'),ensure_ascii=True).encode())>768:
            raise HomeAssistantError('Command exceeds ET-Core packet limit')
        self.hub.send_command(self.device_id,self.CLASS,payload)


async def setup_native(hass, entry, async_add_entities, entity_type):
    hub=hass.data[DOMAIN][entry.entry_id]
    entities={}
    active=True
    @callback
    def receive(msg):
        if not active:return
        device_id=msg.get('id');info=hub.devices.get(device_id,{})
        if msg.get('class')!=entity_type.CLASS or not device_id:return
        if device_id not in entities:
            # Require an authenticated hello before advertising controls.
            if not isinstance(info.get('hello'),dict):return
            entity=entities[device_id]=entity_type(hub,device_id,info)
            async_add_entities([entity])
        entity=entities[device_id]
        boot=info.get('boot')
        if boot!=entity.boot:
            entity.values.clear();entity.boot=boot
        entity.configure(info.get('hello') or {})
        if msg.get('type')=='state' and isinstance(msg.get('payload'),dict):entity.apply_state(msg['payload'])
        if entity.hass:entity.async_write_ha_state()
    @callback
    def status(msg):
        if (entity:=entities.get(msg.get('id'))) is not None and entity.hass:entity.async_write_ha_state()
    @callback
    def removed(device_id):entities.pop(device_id,None)
    unsubscribers=[hub.register_listener(receive),hub.register_status_listener(status),hub.register_removed_listener(removed)]
    @callback
    def unload():
        nonlocal active
        active=False
        for unsubscribe in unsubscribers:
            if unsubscribe is not None:unsubscribe()
        entities.clear()
    entry.async_on_unload(unload)
    for device_id,info in list(hub.devices.items()):
        receive({'id':device_id,'class':info.get('class'),'type':'hello'})
        if device_id in entities and isinstance(info.get('state'),dict):entities[device_id].apply_state(info['state'])
