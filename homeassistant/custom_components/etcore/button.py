"""Native action buttons; an acknowledgement never implies action completion."""
from homeassistant.components.button import ButtonEntity
from .native_entity import NativeEntity, setup_native

async def async_setup_entry(hass,entry,async_add_entities):
    await setup_native(hass,entry,async_add_entities,EtCoreButton)

class EtCoreButton(NativeEntity,ButtonEntity):
    DOMAIN='button'
    CLASS='button.action'
    async def async_press(self):self.send('press',{'op':'press'})
