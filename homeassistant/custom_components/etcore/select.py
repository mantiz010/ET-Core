"""Native selects with bounded advertised options and reported state."""
from homeassistant.components.select import SelectEntity
from homeassistant.exceptions import HomeAssistantError
from .native_entity import NativeEntity, setup_native

async def async_setup_entry(hass,entry,async_add_entities):
    await setup_native(hass,entry,async_add_entities,EtCoreSelect)

class EtCoreSelect(NativeEntity,SelectEntity):
    DOMAIN='select'
    CLASS='select.option'
    def configure(self,hello):
        super().configure(hello)
        options=hello.get('options')
        self._attr_options=list(options) if (isinstance(options,list) and 1<=len(options)<=32 and all(isinstance(v,str) and 1<=len(v.encode())<=128 for v in options) and len(set(options))==len(options)) else []
        if self.values.get('option') not in self._attr_options:self.values.pop('option',None)
    @property
    def current_option(self):return self.values.get('option')
    def apply_state(self,payload):
        if 'option' in payload and (payload['option'] is None or payload['option'] in self.options):self.values['option']=payload['option']
    async def async_select_option(self,option):
        if not isinstance(option,str) or option not in self.options:raise HomeAssistantError('Option was not advertised by the device')
        self.send('select',{'op':'select','option':option})
