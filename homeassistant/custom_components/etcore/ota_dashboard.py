"""Admin-only OTA review API. Registered in the candidate, never auto-uploads."""
import asyncio
from copy import deepcopy
import json
from pathlib import Path
from aiohttp import web
from homeassistant.components.http import HomeAssistantView, KEY_HASS_USER
from .const import DOMAIN
from .ota_workflow import OTAWorkflow, target
from .ota_image import MAX_IMAGE

KEY='etcore_ota_dashboard'
MAX_BACKUP=32*1024*1024
LIMITS={'device_id':128,'image':MAX_IMAGE,'manifest':16384,'backup':MAX_BACKUP,'receipt':16384}


def snapshot(hass,device_id):
    matches=[]
    for entry_id,hub in hass.data.get(DOMAIN,{}).items():
        diag=hub.get_diag_snapshot()
        matches.extend((entry_id,diag,d) for d in diag['devices'] if d['id']==device_id)
    if len(matches)!=1:raise ValueError('Select exactly one known device')
    entry_id,hub,device=matches[0];hello=device.get('hello') or {}
    return {'device_id':device_id,'hub_id':entry_id,'online':device.get('online') is True,
            'authenticated':hub.get('encrypted') is True and bool(device.get('rx_session')),
            'boot':device.get('boot'),'firmware':hello.get('fw'),'hardware_id':hello.get('hardware_id'),
            'address':device.get('last_addr'),'hardware':deepcopy(hello.get('hardware')),'ota':deepcopy(hello.get('ota'))}


class OTADashboard:
    def __init__(self,hass):
        self.hass=hass;self.root=Path(hass.config.path('.storage','etcore_ota'))
        self.init_lock=asyncio.Lock();self.operation_lock=asyncio.Lock();self.manager=None;self.worker=None
        self.loop=asyncio.get_running_loop()

    async def capture(self,device_id):
        return snapshot(self.hass,device_id)

    def capture_from_worker(self,device_id):
        future=asyncio.run_coroutine_threadsafe(self.capture(device_id),self.loop)
        try:return future.result(timeout=5)
        except BaseException:
            future.cancel();raise

    async def ensure(self):
        async with self.init_lock:
            if self.manager is None:
                self.manager=await self.hass.async_add_executor_job(OTAWorkflow,self.root,self.capture_from_worker)
        return self.manager

    @property
    def busy(self):
        return self.worker is not None and not self.worker.done()

    async def status(self):
        manager=await self.ensure()
        records=await self.hass.async_add_executor_job(lambda:json.loads(manager.index.read_text()))
        devices=[]
        ids={d['id'] for h in self.hass.data.get(DOMAIN,{}).values() for d in h.get_diag_snapshot()['devices']}
        for device_id in sorted(ids):
            try:
                info=target(snapshot(self.hass,device_id))
                if info['hardware']['flash_bytes']>MAX_BACKUP:raise ValueError('Backup exceeds dashboard size limit')
                devices.append({'id':device_id,'ready':True,'reason':'Hardware metadata available'})
            except (ValueError,TypeError):
                devices.append({'id':device_id,'ready':False,'reason':'Online encrypted device, hardware metadata and SHA256-protected OTA are required'})
        return {'plans':records,'devices':devices,'busy':self.busy,'backup_limit':MAX_BACKUP}

    async def prepare(self,request):
        async with self.operation_lock:
            if self.busy:raise ValueError('An upload is already active')
            manager=await self.ensure()
            reader=await request.multipart();parts={}
            async with asyncio.timeout(120):
                while part:=await reader.next():
                    name=part.name
                    if name not in LIMITS or name in parts:raise ValueError('Unexpected or duplicate upload field')
                    if part.headers.get('Content-Encoding') or part.headers.get('Content-Transfer-Encoding'):
                        raise ValueError('Encoded upload parts are not accepted')
                    data=bytearray()
                    while chunk:=await part.read_chunk(65536):
                        if len(data)+len(chunk)>LIMITS[name]:raise ValueError('Upload field exceeds size limit')
                        data.extend(chunk)
                    parts[name]=bytes(data)
            if set(parts)!=set(LIMITS):raise ValueError('Select firmware, manifest, backup and backup receipt')
            device_id=parts['device_id'].decode('utf-8')
            manifest=json.loads(parts['manifest']);receipt=json.loads(parts['receipt'])
            return await self.hass.async_add_executor_job(manager.prepare,device_id,parts['image'],manifest,parts['backup'],receipt)

    async def start(self,data):
        async with self.operation_lock:
            if self.busy:raise ValueError('An upload is already active')
            manager=await self.ensure();plan_id=data.get('plan_id')
            record=manager.records.get(plan_id)
            if not record or record['phase']!='review':raise ValueError('Select an unstarted reviewed plan')
            if data.get('confirm') is not True or data.get('confirm_sha256')!=record['image']['sha256']:
                raise ValueError('Confirm the exact reviewed plan')
            password=data.get('password')
            if not isinstance(password,str) or not 1<=len(password)<=256:raise ValueError('OTA password required')
            # Validation is repeated by execute immediately before any network write.
            if target(snapshot(self.hass,record['target']['device_id']))!=record['target']:
                raise ValueError('Device changed since review; prepare again')
            async def run():
                try:
                    return await self.hass.async_add_executor_job(lambda:manager.execute(plan_id,confirm_sha256=data['confirm_sha256'],password=password))
                except (ValueError,OSError):
                    record.update(phase='failed',failure='pre_upload_validation_failed')
                    await self.hass.async_add_executor_job(manager._save)
            self.worker=self.hass.async_create_background_task(run(),'etcore_ota_upload')
            return {'plan_id':plan_id,'accepted':True}

    async def cancel(self,data):
        async with self.operation_lock:
            if self.busy:raise ValueError('An upload is already active; it cannot be rolled back by Cancel')
            manager=await self.ensure()
            if data.get('plan_id') not in manager.records:raise ValueError('Unknown plan')
            await self.hass.async_add_executor_job(manager.cancel,data['plan_id'])
            return {'cancelled':True}


class OTAView(HomeAssistantView):
    url='/etcore/api/ota'
    extra_urls=['/etcore/api/ota/{action}']
    name='etcore:ota'
    requires_auth=True
    max_body_size=MAX_BACKUP+MAX_IMAGE+65536

    def __init__(self,hass):
        self.hass=hass

    def service(self,request):
        user=request.get(KEY_HASS_USER)
        if not user or not user.is_admin:raise web.HTTPForbidden()
        hass=self.hass
        if KEY not in hass.data:hass.data[KEY]=OTADashboard(hass)
        return hass.data[KEY]

    async def get(self,request,action=None):
        service=self.service(request)
        if action is not None:raise web.HTTPNotFound()
        return web.json_response(await service.status(),headers={'Cache-Control':'no-store'})

    async def post(self,request,action=None):
        service=self.service(request)
        try:
            if action=='prepare':result=await service.prepare(request)
            elif action in ('upload','cancel'):
                data=bytearray()
                async for chunk in request.content.iter_chunked(4096):
                    if len(data)+len(chunk)>4096:raise ValueError('Request too large')
                    data.extend(chunk)
                data=json.loads(data)
                if not isinstance(data,dict):raise ValueError('Expected an object')
                result=await (service.start(data) if action=='upload' else service.cancel(data))
            else:raise web.HTTPNotFound()
        except (ValueError,TypeError,UnicodeError,KeyError,TimeoutError):
            # Do not echo arbitrary request fields, firmware contents or passwords.
            return web.json_response({'error':'Review failed: check the selected files, target metadata and plan confirmation.'},status=400)
        return web.json_response(result,status=202 if action=='upload' else 200,headers={'Cache-Control':'no-store'})


def setup_ota_dashboard(hass):
    hass.http.register_view(OTAView(hass))
