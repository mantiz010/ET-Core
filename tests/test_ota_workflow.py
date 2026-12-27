import copy,hashlib,importlib,json,struct,sys,tempfile,types,unittest
from pathlib import Path
root=Path(__file__).parents[1]/'homeassistant/custom_components/etcore'
pkg=types.ModuleType('ota_test_target');pkg.__path__=[str(root)];sys.modules[pkg.__name__]=pkg
image=importlib.import_module(pkg.__name__+'.ota_image')
workflow=importlib.import_module(pkg.__name__+'.ota_workflow')

def app(chip=9,flash=2,version='2.0',payload=b''):
 header=bytearray(24);header[:4]=bytes([0xe9,1,2,flash<<4]);struct.pack_into('<H',header,12,chip);header[23]=1
 desc=bytearray(256);struct.pack_into('<I',desc,0,0xabcd5432);desc[16:16+len(version)]=version.encode();desc[48:55]=b'fixture'
 segment=bytes(desc)+payload
 data=bytes(header)+struct.pack('<II',0x3c000020,len(segment))+segment
 checksum=0xef
 for b in segment:checksum^=b
 data+=b'\0'*(15-len(data)%16)+bytes([checksum])
 return data+hashlib.sha256(data).digest()

def device():
 return {'authenticated':True,'online':True,'device_id':'bench','hub_id':'hub','boot':'boot1','firmware':'old','hardware_id':'bench-chip','address':'127.0.0.1',
 'hardware':{'board_id':'bench-s3-n4','chip_id':9,'revision':0,'flash_bytes':4*1024*1024,'slot_bytes':1024*1024,'partition_sha256':'a'*64,'secure_boot':False,'flash_encryption':False},
 'ota':{'type':'arduino','ready':True,'password_protected':True,'auth':'sha256','port':3232}}

def manifest(data):
 return {'schema':'etcore-ota-package/v1','image_sha256':hashlib.sha256(data).hexdigest(),'board_id':'bench-s3-n4','partition_sha256':'a'*64,'app_version':'2.0','project':'fixture','etcore_firmware':'new'}

class ImageTests(unittest.TestCase):
 def test_valid_descriptor(self):
  d=image.inspect_image(app());self.assertEqual(d.chip_id,9);self.assertEqual(d.app_version,'2.0');self.assertEqual(d.project,'fixture')
 def test_corruption_and_merged_images(self):
  good=app()
  for bad in [b'',good[:-1],good+b'\xff'*32,b'\xff'*4096+good,good[:60]+b'\xff'+good[61:],good[:23]+b'\0'+good[24:]]:
   with self.subTest(size=len(bad)),self.assertRaises(ValueError):image.inspect_image(bad)
 def test_bootloader_rejected(self):
  bad=bytearray(app());bad[32:36]=b'\0'*4
  checksum=0xef
  for b in bad[32:288]:checksum^=b
  bad[303]=checksum;bad[304:]=hashlib.sha256(bad[:304]).digest()
  with self.assertRaisesRegex(ValueError,'descriptor'):image.inspect_image(bytes(bad))

class WorkflowTests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
  self.now=1000;self.dev=device();self.calls=0;self.data=app();self.backup=b'\xff'*(4*1024*1024)
  self.w=workflow.OTAWorkflow(self.tmp.name,lambda _:copy.deepcopy(self.dev),sender=self.send,clock=lambda:self.now,sleep=self.sleep)
 def sleep(self,n):self.now+=n
 def send(self,*args,progress):
  self.calls+=1;progress(20);progress(100);self.dev.update(boot='boot2',firmware='new')
 def receipt(self):return {'schema':'etcore-flash-backup/v1','device_id':'bench','hardware_id':'bench-chip','flash_bytes':len(self.backup),'sha256':hashlib.sha256(self.backup).hexdigest(),'readback_verified':True}
 def prepare(self):return self.w.prepare('bench',self.data,manifest(self.data),self.backup,self.receipt())
 def execute(self,r,**kw):return self.w.execute(r['plan_id'],confirm_sha256=r['image']['sha256'],password='test-only-secret',verify_seconds=2,**kw)
 def test_prepare_is_read_only_and_backs_up(self):
  r=self.prepare();self.assertEqual(self.calls,0);self.assertEqual(r['phase'],'review')
  self.assertEqual((Path(self.tmp.name)/(r['plan_id']+'.backup')).read_bytes(),self.backup)
  self.assertEqual((Path(self.tmp.name)/'plans.json').stat().st_mode & 0o777,0o600)
 def test_success_requires_reboot_version_and_is_not_retried(self):
  r=self.prepare();result=self.execute(r);self.assertEqual(result['phase'],'succeeded');self.assertEqual(self.calls,1)
  with self.assertRaises(ValueError):self.execute(r)
  self.assertNotIn('test-only-secret',(Path(self.tmp.name)/'plans.json').read_text())
 def test_missing_hardware_auth_and_ready_block(self):
  for key,value in [('hardware',{}),('authenticated',False),('online',False),('ota',{})]:
   self.dev=device();self.dev[key]=value
   with self.subTest(key=key),self.assertRaises(ValueError):self.prepare()
  self.assertEqual(self.calls,0)
 def test_wrong_board_manifest_hash_and_partition_block(self):
  for k,v in [('board_id','wrong'),('partition_sha256','b'*64),('image_sha256','b'*64),('app_version','bad'),('project','bad')]:
   m=manifest(self.data);m[k]=v
   with self.subTest(key=k),self.assertRaises(ValueError):self.w.prepare('bench',self.data,m,self.backup,self.receipt())
 def test_wrong_chip_flash_and_slot_block(self):
  for data in [app(chip=0),app(flash=3)]:
   with self.assertRaises(ValueError):self.w.prepare('bench',data,manifest(data),self.backup,self.receipt())
  self.dev['hardware']['slot_bytes']=100
  with self.assertRaises(ValueError):self.prepare()
 def test_security_modes_and_revision_block(self):
  for key in ['secure_boot','flash_encryption']:
   self.dev=device();self.dev['hardware'][key]=True
   with self.assertRaises(ValueError):self.prepare()
 def test_backup_required(self):
  with self.assertRaises(ValueError):self.w.prepare('bench',self.data,manifest(self.data),b'',self.receipt())
 def test_wrong_backup_receipt_blocks(self):
  receipt=self.receipt();receipt['hardware_id']='different-device'
  with self.assertRaises(ValueError):self.w.prepare('bench',self.data,manifest(self.data),self.backup,receipt)
  self.assertEqual(self.calls,0)
 def test_confirmation_and_expiry(self):
  r=self.prepare()
  with self.assertRaises(ValueError):self.w.execute(r['plan_id'],confirm_sha256='b'*64,password='secret')
  self.now+=901
  with self.assertRaises(ValueError):self.execute(r)
  self.assertEqual(self.calls,0)
 def test_staged_image_or_backup_changed(self):
  for suffix in ['.bin','.backup']:
   r=self.prepare();(Path(self.tmp.name)/(r['plan_id']+suffix)).write_bytes(b'changed')
   with self.assertRaises(ValueError):self.execute(r)
  self.assertEqual(self.calls,0)
 def test_device_changes_require_review_again(self):
  for field in ['boot','address','hardware_id']:
   self.dev=device();r=self.prepare();self.dev[field]='127.0.0.2' if field=='address' else 'changed'
   with self.assertRaises(ValueError):self.execute(r)
  self.assertEqual(self.calls,0)
 def test_acceptance_without_reboot_is_unconfirmed(self):
  self.w.sender=lambda *a,**kw:None
  self.assertEqual(self.execute(self.prepare())['phase'],'unconfirmed')
 def test_old_version_new_boot_fails(self):
  self.w.sender=lambda *a,**kw:self.dev.update(boot='boot2')
  self.assertEqual(self.execute(self.prepare())['failure'],'unexpected_version_after_reboot')
 def test_network_or_auth_failure_not_retried(self):
  def fail(*a,**kw):self.calls+=1;raise workflow.UploadError('authentication_failed')
  self.w.sender=fail;r=self.prepare();result=self.execute(r);self.assertEqual(result['phase'],'failed');self.assertEqual(self.calls,1)
  with self.assertRaises(ValueError):self.execute(r)
 def test_exceptions_do_not_leak_secrets(self):
  def fail(*a,**kw):raise RuntimeError('test-only-secret')
  self.w.sender=fail;self.execute(self.prepare());self.assertNotIn('test-only-secret',(Path(self.tmp.name)/'plans.json').read_text())
 def test_restart_marks_active_work_interrupted(self):
  r=self.prepare();self.w.records[r['plan_id']]['phase']='uploading';self.w._save()
  new=workflow.OTAWorkflow(self.tmp.name,lambda _:self.dev);self.assertEqual(new.records[r['plan_id']]['phase'],'interrupted')
  self.assertEqual(self.calls,0)
 def test_operator_interrupt_is_saved_without_retry(self):
  def interrupt(*a,**kw):self.calls+=1;raise KeyboardInterrupt()
  self.w.sender=interrupt;r=self.prepare()
  with self.assertRaises(KeyboardInterrupt):self.execute(r)
  self.assertEqual(self.w.records[r['plan_id']]['phase'],'interrupted');self.assertEqual(self.calls,1)
  with self.assertRaises(ValueError):self.execute(r)
 def test_cancel_before_upload(self):
  r=self.prepare();self.w.cancel(r['plan_id'])
  with self.assertRaises(ValueError):self.execute(r)
  self.assertEqual(self.calls,0)
if __name__=='__main__':unittest.main()
