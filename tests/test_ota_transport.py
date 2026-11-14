"""Loopback fake ArduinoOTA device. Never uses a LAN address or real firmware."""
import hashlib,hmac,importlib,socket,sys,threading,time,types,unittest
from pathlib import Path
pkg=types.ModuleType('ota_transport_tests');pkg.__path__=[str(Path(__file__).parents[1]/'homeassistant/custom_components/etcore')];sys.modules[pkg.__name__]=pkg
m=importlib.import_module(pkg.__name__+'.ota_transport')

class Peer:
 def __init__(self,mode='ok'):
  self.mode=mode;self.received=bytearray();self.invites=0;self.failure=None
  self.sock=socket.socket(socket.AF_INET,socket.SOCK_DGRAM);self.sock.bind(('127.0.0.1',0));self.sock.settimeout(2)
  self.port=self.sock.getsockname()[1];self.thread=threading.Thread(target=self.run,daemon=True);self.thread.start()
 def run(self):
  try:
   packet,addr=self.sock.recvfrom(1024);self.invites+=1;command,port,size,md5=packet.decode().split();assert command=='0';size=int(size)
   if self.mode=='noauth':self.sock.sendto(b'OK',addr);return
   if self.mode=='legacy':self.sock.sendto(b'AUTH '+b'a'*32,addr);return
   nonce='a'*64;self.sock.sendto(('AUTH '+nonce).encode(),addr)
   packet,addr=self.sock.recvfrom(1024);command,cnonce,response=packet.decode().split();assert command=='200'
   password_hash=hashlib.sha256(b'bench-secret').hexdigest()
   key=hashlib.pbkdf2_hmac('sha256',password_hash.encode(),(nonce+':'+cnonce).encode(),10000).hex()
   expected=hashlib.sha256((key+':'+nonce+':'+cnonce).encode()).hexdigest()
   if self.mode=='badpassword' or not hmac.compare_digest(response,expected):self.sock.sendto(b'Authentication Failed',addr);return
   self.sock.sendto(b'OK',addr)
   with socket.create_connection(('127.0.0.1',int(port)),timeout=2) as tcp:
    while len(self.received)<size:
     data=tcp.recv(min(1024,size-len(self.received)))
     if not data:return
     self.received.extend(data)
     if self.mode=='earlyok':tcp.sendall(b'OK');return
     if self.mode=='disconnect':return
     tcp.sendall(str(len(data)).encode())
    assert hashlib.md5(self.received).hexdigest()==md5
    if self.mode=='reject':tcp.sendall(b'ERROR');return
    if self.mode=='stall':time.sleep(.25);return
    # TCP is a byte stream: final response may arrive fragmented.
    time.sleep(.005);tcp.sendall(b'O');time.sleep(.005);tcp.sendall(b'K')
  except (BrokenPipeError,ConnectionResetError):pass
  except Exception as exc:self.failure=exc
  finally:self.sock.close()
 def close(self):
  self.thread.join(3)
  if self.failure:raise self.failure

class TransportTests(unittest.TestCase):
 def test_full_review_upload_and_reboot_workflow(self):
  import tempfile
  from test_ota_workflow import app,device,manifest
  engine=importlib.import_module(pkg.__name__+'.ota_workflow')
  peer=Peer();self.addCleanup(peer.close);data=app(payload=b'bench-only'*350)
  state=device();state['ota']['port']=peer.port
  def snapshot(_):
   if len(peer.received)==len(data) and not peer.thread.is_alive():
    state.update(boot='boot2',firmware='new')
   return state.copy()
  backup=b'\xff'*(4*1024*1024)
  receipt={'schema':'etcore-flash-backup/v1','device_id':'bench','hardware_id':'bench-chip','flash_bytes':len(backup),'sha256':hashlib.sha256(backup).hexdigest(),'readback_verified':True}
  with tempfile.TemporaryDirectory() as directory:
   w=engine.OTAWorkflow(directory,snapshot)
   plan=w.prepare('bench',data,manifest(data),backup,receipt)
   self.assertEqual(peer.invites,0)
   result=w.execute(plan['plan_id'],confirm_sha256=plan['image']['sha256'],password='bench-secret',verify_seconds=3)
   self.assertEqual(result['phase'],'succeeded');self.assertEqual(peer.received,data)

 def test_authenticated_upload_and_fragmented_final_ok(self):
  peer=Peer();self.addCleanup(peer.close);progress=[];data=b'bench-only'*350
  m.upload('127.0.0.1',peer.port,data,'bench-secret',local_host='127.0.0.1',timeout=1,total_timeout=3,progress=progress.append)
  self.assertEqual(peer.received,data);self.assertEqual(peer.invites,1);self.assertEqual(progress[-1],100);self.assertEqual(progress,sorted(progress))
 def test_failed_transfers_never_retry(self):
  for mode in ['noauth','legacy','badpassword','earlyok','disconnect','reject','stall']:
   with self.subTest(mode=mode):
    peer=Peer(mode)
    try:
     with self.assertRaises(m.UploadError):m.upload('127.0.0.1',peer.port,b'x'*3500,'bench-secret',local_host='127.0.0.1',timeout=.1,total_timeout=.2)
     self.assertEqual(peer.invites,1)
    finally:peer.close()
 def test_missing_password_never_contacts_device(self):
  with self.assertRaises(m.UploadError):m.upload('127.0.0.1',3232,b'x','')
 def test_no_broadcast_or_multicast(self):
  for host in ['0.0.0.0','255.255.255.255','239.10.0.2']:
   with self.assertRaises(m.UploadError):m.upload(host,3232,b'x','test')
if __name__=='__main__':unittest.main()
