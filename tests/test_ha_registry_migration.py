import importlib,sys,types,unittest,tempfile
from pathlib import Path
from homeassistant.core import HomeAssistant
from homeassistant.config_entries import ConfigEntries
from homeassistant.helpers import entity_registry as er, device_registry as dr, area_registry as ar, floor_registry as fr
pkg=types.ModuleType('ha_migration_target');pkg.__path__=[str(Path(__file__).parents[1]/'homeassistant/custom_components/etcore')];sys.modules[pkg.__name__]=pkg
m=importlib.import_module(pkg.__name__+'.migration_manager')
class RegistryTests(unittest.IsolatedAsyncioTestCase):
 async def test_real_registry_handover_preserves_registry_ids_and_rolls_back(self):
  with tempfile.TemporaryDirectory(prefix='etcore-offline-registry-') as directory:
   hass=HomeAssistant(directory);hass.config_entries=ConfigEntries(hass,{});await hass.config_entries.async_initialize();await fr.async_load(hass);await ar.async_load(hass);dr.async_setup(hass);await dr.async_load(hass);await er.async_load(hass,load_empty=True);registry=er.async_get(hass)
   old=registry.async_get_or_create('sensor','mqtt','fixture-source',suggested_object_id='migration_original')
   new=registry.async_get_or_create('sensor','etcore','fixture-destination',suggested_object_id='migration_candidate')
   adapter=m.HARegistry(registry);migration=m.plan(adapter,old.entity_id,new.entity_id)
   m.apply(adapter,migration)
   self.assertEqual(registry.async_get(old.entity_id).id,new.id)
   self.assertEqual(registry.async_get(migration.backup).id,old.id)
   self.assertEqual(registry.async_get(migration.backup).disabled_by,er.RegistryEntryDisabler.USER)
   m.rollback(adapter,migration)
   self.assertEqual(registry.async_get(old.entity_id).id,old.id)
   self.assertEqual(registry.async_get(new.entity_id).id,new.id)
   self.assertIsNone(registry.async_get(old.entity_id).disabled_by)
   await hass.async_stop(force=True)
if __name__=='__main__':unittest.main()
