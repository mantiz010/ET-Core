"""Native bounded plain text; secrets should not be represented as state."""
from homeassistant.components.text import TextEntity,TextMode
from homeassistant.exceptions import HomeAssistantError
from .native_entity import NativeEntity,setup_native

async def async_setup_entry(hass,entry,async_add_entities):
    await setup_native(hass,entry,async_add_entities,EtCoreText)

class EtCoreText(NativeEntity,TextEntity):
    DOMAIN='text'
    CLASS='text.value'
    _attr_mode=TextMode.TEXT
    def configure(self,hello):
        super().configure(hello)
        low,high=hello.get('min_length',0),hello.get('max_length',255)
        self.metadata_valid=type(low) is int and type(high) is int and 0<=low<=high<=255
        self._attr_native_min,self._attr_native_max=(low,high) if self.metadata_valid else (0,0)
    def valid(self,value):
        return (self.metadata_valid and isinstance(value,str) and self.native_min<=len(value)<=self.native_max
                and len(value.encode())<=640 and not any(ord(c)<32 or ord(c)==127 for c in value))
    @property
    def native_value(self):return self.values.get('value')
    def apply_state(self,payload):
        if 'value' in payload and (payload['value'] is None or self.valid(payload['value'])):self.values['value']=payload['value']
    async def async_set_value(self,value):
        if not self.valid(value):raise HomeAssistantError('Text violates the advertised length or transport bounds')
        self.send('set_value',{'op':'set_value','value':value})
