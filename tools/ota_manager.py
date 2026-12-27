#!/usr/bin/env python3
"""Operator OTA candidate. Local inspect/status are read-only; upload is explicit.

No URL firmware downloads, discovery, live defaults or auto-retries. Passwords
are read via getpass; HA token is read from a protected file, never an argument.
"""
import argparse
import fcntl
import getpass
import importlib
import json
import os
from pathlib import Path
import sys
import types
import urllib.request
import urllib.parse

ROOT=Path(__file__).resolve().parents[1]
pkg=types.ModuleType('etcore_ota_tool');pkg.__path__=[str(ROOT/'homeassistant/custom_components/etcore')];sys.modules[pkg.__name__]=pkg
images=importlib.import_module(pkg.__name__+'.ota_image')
workflow=importlib.import_module(pkg.__name__+'.ota_workflow')


def snapshot_from_diag(diag, device_id):
    matches=[(h,d) for h in diag.get('hubs',[]) for d in h.get('devices',[]) if d.get('id')==device_id]
    if len(matches)!=1:raise ValueError('Device must resolve to exactly one hub')
    h,d=matches[0];hello=d.get('hello') or {}
    return {'authenticated':h.get('encrypted') is True and bool(d.get('rx_session')),
            'online':d.get('online') is True,'device_id':device_id,
            'hub_id':h.get('entry_id'),'boot':d.get('boot'),'firmware':hello.get('fw'),
            'hardware_id':hello.get('hardware_id'),'address':d.get('last_addr'),
            'hardware':hello.get('hardware'),'ota':hello.get('ota')}


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):
        raise ValueError('HA redirects are not accepted; use the exact trusted URL')


class HASnapshots:
    def __init__(self,url,token_file):
        parsed=urllib.parse.urlsplit(url)
        if parsed.scheme not in ('http','https') or not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment or parsed.path not in ('','/'):
            raise ValueError('Use the exact trusted Home Assistant origin')
        path=Path(token_file)
        if path.stat().st_mode & 0o077:raise ValueError('Token file must be private (mode 600)')
        self.token=path.read_text().strip()
        if self.token.startswith('{'):self.token=json.loads(self.token)['ha_token']
        self.url=url.rstrip('/')+'/etcore/api/diag?since=0'
        self.opener=urllib.request.build_opener(NoRedirect())
    def __call__(self,device_id):
        req=urllib.request.Request(self.url,headers={'Authorization':'Bearer '+self.token})
        with self.opener.open(req,timeout=5) as response:
            raw=response.read(8*1024*1024+1)
            if len(raw)>8*1024*1024:raise ValueError('Diagnostic response too large')
        return snapshot_from_diag(json.loads(raw),device_id)


def read_file(path,maximum):
    with open(path,'rb') as f:data=f.read(maximum+1)
    if len(data)>maximum:raise ValueError('Artifact exceeds size limit')
    return data


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--store',type=Path,default=Path.home()/'.local/share/etcore-ota')
    parser.add_argument('--ha-url');parser.add_argument('--token-file')
    sub=parser.add_subparsers(dest='action',required=True)
    inspect=sub.add_parser('inspect');inspect.add_argument('image')
    sub.add_parser('status')
    prepare=sub.add_parser('prepare');prepare.add_argument('device_id');prepare.add_argument('image');prepare.add_argument('manifest');prepare.add_argument('backup');prepare.add_argument('backup_receipt')
    run=sub.add_parser('upload');run.add_argument('plan_id');run.add_argument('--confirm-sha256',required=True)
    cancel=sub.add_parser('cancel');cancel.add_argument('plan_id')
    args=parser.parse_args()
    if args.action=='inspect':
        from dataclasses import asdict
        print(json.dumps(asdict(images.inspect_image(read_file(args.image,images.MAX_IMAGE))),indent=2));return
    if args.action=='status':
        p=args.store/'plans.json';print(p.read_text() if p.exists() else '{}');return
    args.store.mkdir(mode=0o700,parents=True,exist_ok=True)
    fd=os.open(args.store/'.lock',os.O_CREAT|os.O_RDWR,0o600)
    with os.fdopen(fd,'w') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        source=HASnapshots(args.ha_url,args.token_file) if args.action!='cancel' else lambda _:{}
        manager=workflow.OTAWorkflow(args.store,source)
        if args.action=='prepare':
            result=manager.prepare(args.device_id,read_file(args.image,images.MAX_IMAGE),json.loads(read_file(args.manifest,16384)),
                read_file(args.backup,128*1024*1024),json.loads(read_file(args.backup_receipt,16384)))
        elif args.action=='upload':
            result=manager.execute(args.plan_id,confirm_sha256=args.confirm_sha256,password=getpass.getpass('OTA password: '))
        else:
            manager.cancel(args.plan_id);result=manager.records[args.plan_id]
        print(json.dumps(result,indent=2))
        if result.get('phase') in ('failed','unconfirmed','interrupted'):return 2
    return 0


if __name__=='__main__':
    try:sys.exit(main())
    except Exception as exc:
        # Avoid printing arbitrary transport errors, tokens or password-bearing URLs.
        print('OTA operation stopped: '+(str(exc) if isinstance(exc,ValueError) else type(exc).__name__),file=sys.stderr)
        sys.exit(1)
