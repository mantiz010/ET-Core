"""Offline-reviewed OTA workflow. No live deployment or automatic retries.

The caller supplies authenticated ET-Core snapshots. Targets must explicitly
report their board/partition/security contract; missing data blocks preparation.
A plan binds image bytes, backup bytes, target identity, address and boot.
"""
from dataclasses import asdict
from pathlib import Path
import hashlib
import ipaddress
import json
import os
import secrets
import time
from .ota_image import inspect_image, digest, MAX_IMAGE
from .ota_transport import upload, UploadError

ACTIVE = {'uploading', 'awaiting_reboot'}
HARDWARE = ('board_id','chip_id','revision','flash_bytes','slot_bytes','partition_sha256','secure_boot','flash_encryption')


def token(value):
    if not isinstance(value,str) or not 1 <= len(value) <= 128 or any(ord(c)<32 for c in value):
        raise ValueError('Invalid metadata identifier')
    return value


def sha(data):
    return hashlib.sha256(data).hexdigest()


def target(snapshot):
    if not isinstance(snapshot,dict) or snapshot.get('authenticated') is not True or snapshot.get('online') is not True:
        raise ValueError('Fresh authenticated online device required')
    for key in ['device_id','hub_id','boot','firmware','hardware_id']:
        token(snapshot.get(key))
    address=ipaddress.IPv4Address(snapshot.get('address'))
    if address.is_multicast or address.is_unspecified or str(address)=='255.255.255.255':
        raise ValueError('Invalid device address')
    ota=snapshot.get('ota')
    if not isinstance(ota,dict) or ota.get('ready') is not True or ota.get('type')!='arduino':
        raise ValueError('ArduinoOTA readiness not reported')
    if ota.get('password_protected') is not True or ota.get('auth')!='sha256':
        raise ValueError('Modern password-protected OTA must be explicitly reported')
    if type(ota.get('port')) is not int or not 1<=ota['port']<=65535:
        raise ValueError('Invalid OTA port')
    hw=snapshot.get('hardware')
    if not isinstance(hw,dict) or any(k not in hw for k in HARDWARE):
        raise ValueError('Verified board and OTA slot metadata not reported')
    token(hw['board_id']);digest(hw['partition_sha256'])
    for key in ['chip_id','revision','flash_bytes','slot_bytes']:
        if type(hw[key]) is not int or hw[key]<0:
            raise ValueError('Invalid hardware geometry')
    if not 0<hw['slot_bytes']<=hw['flash_bytes']<=128*1024*1024:
        raise ValueError('Invalid flash/slot size')
    if hw['secure_boot'] is not False or hw['flash_encryption'] is not False:
        raise ValueError('Secure-boot/encrypted-flash update workflow is not supported yet')
    return {k:snapshot[k] for k in ['device_id','hub_id','boot','firmware','hardware_id','address']} | {
        'ota':{k:ota[k] for k in ['type','ready','password_protected','auth','port']},
        'hardware':{k:hw[k] for k in HARDWARE}}


class OTAWorkflow:
    """Single-owner durable workflow. Caller must serialize access to the store."""
    def __init__(self, directory, snapshot, *, sender=upload, clock=time.time, sleep=time.sleep):
        self.root=Path(directory);self.root.mkdir(parents=True,exist_ok=True,mode=0o700)
        self.snapshot,self.sender,self.clock,self.sleep=snapshot,sender,clock,sleep
        self.index=self.root/'plans.json'
        self.records=json.loads(self.index.read_text()) if self.index.exists() else {}
        for record in self.records.values():
            if record['phase'] in ACTIVE:
                record.update(phase='interrupted',failure='manager_restarted',finished=self.clock())
        self._save()

    def _save(self):
        temp=self.index.with_suffix('.tmp')
        fd=os.open(temp,os.O_WRONLY|os.O_CREAT|os.O_TRUNC,0o600)
        with os.fdopen(fd,'w') as f:
            json.dump(self.records,f,indent=2);f.flush();os.fsync(f.fileno())
        os.replace(temp,self.index)
        fd=os.open(self.root,os.O_RDONLY)
        try:os.fsync(fd)
        finally:os.close(fd)

    def _read(self, name, expected):
        data=(self.root/name).read_bytes()
        if sha(data)!=expected:raise ValueError('Staged artifact changed after review')
        return data

    def prepare(self, device_id, image, manifest, backup, backup_receipt):
        current=target(self.snapshot(device_id))
        if current['device_id']!=device_id:raise ValueError('Wrong target device')
        if any(r['target']['device_id']==device_id and r['phase'] in ACTIVE for r in self.records.values()):
            raise ValueError('Device update already active')
        app=inspect_image(image);hw=current['hardware']
        if not isinstance(manifest,dict) or manifest.get('schema')!='etcore-ota-package/v1':
            raise ValueError('Reviewed build manifest required')
        for field in ['board_id','partition_sha256']:
            if manifest.get(field)!=hw[field]:raise ValueError('Image board/partition contract does not match device')
        if manifest.get('image_sha256')!=app.sha256 or manifest.get('app_version')!=app.app_version or manifest.get('project')!=app.project:
            raise ValueError('Build manifest does not match application image')
        desired=token(manifest.get('etcore_firmware'))
        if desired==current['firmware']:raise ValueError('Version already installed')
        if app.chip_id!=hw['chip_id'] or app.flash_bytes!=hw['flash_bytes'] or app.size>hw['slot_bytes']:
            raise ValueError('Image chip, flash size or OTA slot mismatch')
        if hw['revision']<app.min_revision or (app.max_revision not in (0,65535) and hw['revision']>app.max_revision):
            raise ValueError('Image does not support this chip revision')
        if app.secure_version!=0:raise ValueError('Anti-rollback image requires a separate reviewed workflow')
        if not isinstance(backup,bytes) or len(backup)!=hw['flash_bytes']:
            raise ValueError('Saved full-flash backup matching flash capacity is required')
        if not isinstance(backup_receipt,dict) or any(backup_receipt.get(k)!=v for k,v in {
            'schema':'etcore-flash-backup/v1','device_id':device_id,
            'hardware_id':current['hardware_id'],'flash_bytes':hw['flash_bytes'],
            'sha256':sha(backup),'readback_verified':True}.items()):
            raise ValueError('Matching verified backup receipt required')
        request=secrets.token_hex(16)
        for name,data in [(request+'.bin',image),(request+'.backup',backup)]:
            fd=os.open(self.root/name,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
            with os.fdopen(fd,'wb') as f:f.write(data);f.flush();os.fsync(f.fileno())
        record={'plan_id':request,'phase':'review','created':self.clock(),'expires':self.clock()+900,
                'target':current,'target_version':desired,'image':asdict(app),'backup_sha256':sha(backup),
                'progress':0,'failure':None,'verification':None}
        self.records[request]=record;self._save()
        return json.loads(json.dumps(record))

    def cancel(self, plan_id):
        record=self.records[plan_id]
        if record['phase']!='review':raise ValueError('Only an unstarted plan can be cancelled')
        record['phase']='cancelled';self._save()

    def execute(self, plan_id, *, confirm_sha256, password, verify_seconds=90):
        record=self.records[plan_id]
        if record['phase']!='review':raise ValueError('Plan already used or not ready for review')
        if confirm_sha256!=record['image']['sha256']:raise ValueError('Confirm the exact reviewed image SHA256')
        if not isinstance(password,str) or not password:raise ValueError('OTA password required')
        if self.clock()>record['expires']:raise ValueError('Review expired; prepare again')
        now=target(self.snapshot(record['target']['device_id']))
        if now!=record['target']:raise ValueError('Device changed since review; prepare again')
        image=self._read(plan_id+'.bin',record['image']['sha256'])
        self._read(plan_id+'.backup',record['backup_sha256'])
        if inspect_image(image).sha256!=record['image']['sha256']:raise ValueError('Invalid image')
        if any(r is not record and r['target']['device_id']==now['device_id'] and r['phase'] in ACTIVE for r in self.records.values()):
            raise ValueError('Device update already active')
        record.update(phase='uploading',started=self.clock());self._save()
        def progress(value):
            if type(value) is int and record['progress']<=value<=100:
                record['progress']=value;self._save()
        try:
            self.sender(now['address'],now['ota']['port'],image,password,progress=progress)
            record['phase']='awaiting_reboot';self._save()
            deadline=self.clock()+verify_seconds
            while self.clock()<deadline:
                try:
                    raw=self.snapshot(now['device_id'])
                except (OSError,TimeoutError,ValueError):
                    raw={}
                if raw.get('authenticated') is True and raw.get('online') is True:
                    if any(raw.get(k)!=now[k] for k in ['device_id','hub_id','hardware_id']):
                        raise UploadError('post_update_identity_mismatch')
                    if raw.get('boot') and raw['boot']!=now['boot']:
                        if raw.get('firmware')!=record['target_version']:
                            raise UploadError('unexpected_version_after_reboot')
                        record.update(phase='succeeded',verification='authenticated_reboot_and_version',progress=100)
                        break
                self.sleep(1)
            else:
                record.update(phase='unconfirmed',failure='reboot_verification_timeout')
        except (KeyboardInterrupt,SystemExit):
            record.update(phase='interrupted',failure='operator_interrupted')
            raise
        except UploadError as exc:
            record.update(phase='failed',failure=str(exc))
        except Exception:
            # Never persist an exception that could contain a password or payload.
            record.update(phase='failed',failure='update_operation_failed')
        finally:
            record['finished']=self.clock();self._save()
        return json.loads(json.dumps(record))
