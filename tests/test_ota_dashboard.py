import asyncio,copy,hashlib,importlib,io,json,sys,tempfile,types,unittest
from pathlib import Path
from types import SimpleNamespace as NS
from aiohttp import web,FormData
from aiohttp.test_utils import TestClient,TestServer
from homeassistant.components.http import KEY_HASS_USER
from test_ota_workflow import app as image_fixture,device,manifest
pkg=types.ModuleType('ota_dashboard_tests');pkg.__path__=[str(Path(__file__).parents[1]/'homeassistant/custom_components/etcore')];sys.modules[pkg.__name__]=pkg
m=importlib.import_module(pkg.__name__+'.ota_dashboard')

class DashboardTests(unittest.IsolatedAsyncioTestCase):
 async def asyncSetUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.state=device();self.admin=True;self.uploads=0
  def diag():
   d=self.state
   return {'encrypted':d['authenticated'],'devices':[{'id':'bench','online':d['online'],'rx_session':'session','boot':d['boot'],'last_addr':d['address'],
    'hello':{'fw':d['firmware'],'hardware_id':d['hardware_id'],'hardware':copy.deepcopy(d['hardware']),'ota':copy.deepcopy(d['ota'])}}]}
  self.hass=NS(is_stopping=False,data={'etcore':{'hub':NS(get_diag_snapshot=diag)}},config=NS(path=lambda *p:str(Path(self.tmp.name).joinpath(*p))),async_add_executor_job=asyncio.to_thread,async_create_background_task=lambda coro,name:asyncio.create_task(coro,name=name))
  @web.middleware
  async def auth(request,handler):
   request['ha_authenticated']=True;request[KEY_HASS_USER]=NS(is_admin=self.admin);return await handler(request)
  application=web.Application(middlewares=[auth],client_max_size=40*1024*1024)
  view=m.OTAView(self.hass);view.register(self.hass,application,application.router)
  self.client=TestClient(TestServer(application));await self.client.start_server();self.addAsyncCleanup(self.client.close)
  self.image=image_fixture();self.backup=b'\xff'*(4*1024*1024)
 def form(self,extra=False):
  receipt={'schema':'etcore-flash-backup/v1','device_id':'bench','hardware_id':'bench-chip','flash_bytes':len(self.backup),'sha256':hashlib.sha256(self.backup).hexdigest(),'readback_verified':True}
  form=FormData();form.add_field('device_id','bench')
  for key,value in [('image',self.image),('manifest',json.dumps(manifest(self.image)).encode()),('backup',self.backup),('receipt',json.dumps(receipt).encode())]:
   form.add_field(key,io.BytesIO(value),filename='untrusted-name',content_type='application/octet-stream')
  if extra:form.add_field('unknown','bad')
  return form
 async def prepare(self):
  response=await self.client.post('/etcore/api/ota/prepare',data=self.form());self.assertEqual(response.status,200,await response.text());return await response.json()
 async def test_status_never_uploads_and_reports_missing_metadata(self):
  self.state['hardware']={};response=await self.client.get('/etcore/api/ota');data=await response.json()
  self.assertFalse(data['devices'][0]['ready']);self.assertEqual(data['plans'],{});self.assertFalse(data['busy'])
 async def test_nonadmin_blocked_before_creating_store(self):
  self.admin=False
  for path in ['/etcore/api/ota/prepare','/etcore/api/ota/upload','/etcore/api/ota/cancel']:
   response=await self.client.post(path,json={});self.assertEqual(response.status,403)
  response=await self.client.get('/etcore/api/ota');self.assertEqual(response.status,403);self.assertNotIn(m.KEY,self.hass.data)
 async def test_prepare_then_cancel_sends_nothing(self):
  record=await self.prepare();self.assertEqual(record['phase'],'review')
  response=await self.client.post('/etcore/api/ota/cancel',json={'plan_id':record['plan_id']});self.assertEqual(response.status,200)
  data=await (await self.client.get('/etcore/api/ota')).json();self.assertEqual(data['plans'][record['plan_id']]['phase'],'cancelled');self.assertFalse(data['busy'])
 async def test_explicit_upload_rechecks_target_and_verifies_reboot(self):
  record=await self.prepare();service=self.hass.data[m.KEY]
  def sender(*a,progress):self.uploads+=1;progress(100);self.state.update(boot='boot2',firmware='new')
  service.manager.sender=sender
  payload={'plan_id':record['plan_id'],'confirm_sha256':record['image']['sha256'],'confirm':False,'password':'do-not-log-this'}
  response=await self.client.post('/etcore/api/ota/upload',json=payload);self.assertEqual(response.status,400);self.assertEqual(self.uploads,0);self.assertNotIn('do-not-log-this',await response.text())
  payload['confirm']=True
  response=await self.client.post('/etcore/api/ota/upload',json=payload);self.assertEqual(response.status,202)
  await service.worker
  data=await (await self.client.get('/etcore/api/ota')).json();self.assertEqual(data['plans'][record['plan_id']]['phase'],'succeeded');self.assertEqual(self.uploads,1)
  self.assertNotIn('do-not-log-this',service.manager.index.read_text())
  response=await self.client.post('/etcore/api/ota/upload',json=payload);self.assertEqual(response.status,400);self.assertEqual(self.uploads,1)
 async def test_changed_device_blocks_upload(self):
  record=await self.prepare();self.state['boot']='different'
  response=await self.client.post('/etcore/api/ota/upload',json={'plan_id':record['plan_id'],'confirm_sha256':record['image']['sha256'],'confirm':True,'password':'secret'})
  self.assertEqual(response.status,400);self.assertFalse(self.hass.data[m.KEY].busy)
 async def test_duplicate_unknown_fields_and_large_json_rejected(self):
  response=await self.client.post('/etcore/api/ota/prepare',data=self.form(extra=True));self.assertEqual(response.status,400)
  response=await self.client.post('/etcore/api/ota/upload',data=b'x'*5000);self.assertEqual(response.status,400)
if __name__=='__main__':unittest.main()
