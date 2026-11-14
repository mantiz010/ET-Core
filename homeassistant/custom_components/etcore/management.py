"""Administrator-only reviewed migration and firmware tracking API."""
import asyncio
from copy import deepcopy
import voluptuous as vol
from homeassistant.components import websocket_api
from homeassistant.core import callback
from .const import DOMAIN
from .migration_manager import MigrationManager

KEY='etcore_management'


async def manager(hass):
    data=hass.data[KEY]
    async with data['lock']:
        if data.get('manager') is None:data['manager']=await MigrationManager.create(hass)
        return data['manager']


async def migrate(hass,msg):
    current=await manager(hass)
    action=msg['action']
    if action=='list':return deepcopy(current.records)
    if action=='prepare':return dict(zip(('plan_id','record'),await current.prepare(msg.get('original'),msg.get('candidate'))))
    if not msg.get('confirm'):raise ValueError('Explicit confirmation of the reviewed plan is required')
    return await current.execute(msg.get('plan_id'),undo=action=='rollback')


@websocket_api.websocket_command({vol.Required('type'):'etcore/migration',
    vol.Required('action'):vol.In(['list','prepare','apply','rollback']),
    vol.Optional('original'):str,vol.Optional('candidate'):str,
    vol.Optional('plan_id'):str,vol.Optional('confirm',default=False):bool})
@websocket_api.require_admin
@websocket_api.async_response
async def migration_command(hass,connection,msg):
    try:result=await migrate(hass,msg)
    except (ValueError,RuntimeError,OSError) as exc:
        connection.send_error(msg['id'],'migration_failed',str(exc));return
    connection.send_result(msg['id'],result)


def firmware(hass,msg):
    device_id=msg['device_id']
    hubs=[h for h in hass.data.get(DOMAIN,{}).values() if device_id in h.devices]
    if len(hubs)!=1:raise ValueError('Firmware device must resolve to exactly one hub')
    hub=hubs[0];tracker=hub.firmware.get(device_id)
    if tracker is None:raise ValueError('No authenticated firmware metadata received')
    if msg['action']=='track_update':
        if not msg.get('confirm'):raise ValueError('Explicit update tracking confirmation is required')
        if not hub.devices[device_id].get('online'):raise ValueError('Device is offline')
        tracker.begin(msg.get('request_id'),msg.get('target_version'),msg.get('image_sha256'))
    return {'version':tracker.current_version,'ota_ready':tracker.ota_ready,
            'phase':tracker.phase,'progress':tracker.progress,'failure_code':tracker.failure_code,
            'request_id':tracker.request.request_id if tracker.request else None,
            'target_version':tracker.request.target_version if tracker.request else None}


@websocket_api.websocket_command({vol.Required('type'):'etcore/firmware',
    vol.Required('action'):vol.In(['status','track_update']),vol.Required('device_id'):str,
    vol.Optional('request_id'):str,vol.Optional('target_version'):str,
    vol.Optional('image_sha256'):str,vol.Optional('confirm',default=False):bool})
@websocket_api.require_admin
@callback
def firmware_command(hass,connection,msg):
    try:result=firmware(hass,msg)
    except ValueError as exc:
        connection.send_error(msg['id'],'firmware_failed',str(exc));return
    connection.send_result(msg['id'],result)


@callback
def setup_management(hass):
    if KEY in hass.data:return
    hass.data[KEY]={'lock':asyncio.Lock(),'manager':None}
    from .ota_dashboard import setup_ota_dashboard
    setup_ota_dashboard(hass)
    websocket_api.async_register_command(hass,migration_command)
    websocket_api.async_register_command(hass,firmware_command)
