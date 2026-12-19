"""Native single-target thermostats with advertised operating limits."""
import math
from homeassistant.components.climate import ClimateEntity,ClimateEntityFeature as F,HVACMode,HVACAction
from homeassistant.const import UnitOfTemperature
from homeassistant.exceptions import HomeAssistantError
from .native_entity import NativeEntity,setup_native

async def async_setup_entry(hass,entry,async_add_entities):
    await setup_native(hass,entry,async_add_entities,EtCoreClimate)


def finite(value):
    if type(value) not in (int,float):return None
    try:return float(value) if math.isfinite(value) else None
    except (ValueError,OverflowError):return None


class EtCoreClimate(NativeEntity,ClimateEntity):
    DOMAIN='climate'
    CLASS='climate.thermostat'
    _enable_turn_on_off_backwards_compatibility=False
    def configure(self,hello):
        super().configure(hello)
        modes=hello.get('hvac_modes');low=finite(hello.get('min_temp'));high=finite(hello.get('max_temp'));step=finite(hello.get('temp_step'))
        unit=hello.get('temperature_unit')
        self.metadata_valid=(isinstance(modes,list) and 1<=len(modes)<=8 and all(isinstance(v,str) and v in HVACMode._value2member_map_ for v in modes) and len(set(modes))==len(modes) and low is not None and high is not None and -100<=low<high<=200 and step is not None and 0<step<=high-low and unit in {'C','F'})
        self._attr_hvac_modes=[HVACMode(v) for v in modes] if self.metadata_valid else []
        self._attr_min_temp,self._attr_max_temp=(low,high) if self.metadata_valid else (0,0)
        self._attr_target_temperature_step=step if self.metadata_valid else 1
        self._attr_native_temperature_unit=UnitOfTemperature.FAHRENHEIT if unit=='F' else UnitOfTemperature.CELSIUS
        if self.values.get('hvac_mode') not in self.hvac_modes:self.values.pop('hvac_mode',None)
        target=self.values.get('target_temperature')
        if target is not None and not self._valid_target(target):self.values.pop('target_temperature',None)
    @property
    def available(self):return self.metadata_valid and super().available
    @property
    def supported_features(self):return F.TARGET_TEMPERATURE if self.metadata_valid and 'temperature' in self.capabilities else F(0)
    @property
    def native_current_temperature(self):return self.values.get('current_temperature')
    @property
    def native_target_temperature(self):return self.values.get('target_temperature')
    @property
    def hvac_mode(self):return self.values.get('hvac_mode')
    @property
    def hvac_action(self):return self.values.get('hvac_action')
    def _valid_target(self,value):
        number=finite(value)
        return self.metadata_valid and number is not None and self.min_temp<=number<=self.max_temp
    def apply_state(self,payload):
        for key in ['current_temperature','target_temperature']:
            if key not in payload:continue
            value=payload[key];number=finite(value)
            if value is None or number is not None and (key=='current_temperature' or self._valid_target(number)):
                self.values[key]=number
        if 'hvac_mode' in payload:
            mode=payload['hvac_mode']
            if mode is None or isinstance(mode,str) and mode in self.hvac_modes:self.values['hvac_mode']=HVACMode(mode) if mode is not None else None
        if 'hvac_action' in payload:
            action=payload['hvac_action']
            if action is None or isinstance(action,str) and action in HVACAction._value2member_map_:self.values['hvac_action']=HVACAction(action) if action is not None else None
    async def async_set_hvac_mode(self,hvac_mode):
        if not self.metadata_valid or hvac_mode not in self.hvac_modes:raise HomeAssistantError('HVAC mode was not advertised')
        self.send('hvac_mode',{'op':'hvac_mode','mode':str(hvac_mode)})
    async def async_set_temperature(self,**kwargs):
        value=kwargs.get('temperature')
        if set(kwargs)-{'temperature'} or not self._valid_target(value):raise HomeAssistantError('Unsupported temperature request or target outside device limits')
        self.send('temperature',{'op':'temperature','temperature':float(value)})
