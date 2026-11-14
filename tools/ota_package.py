#!/usr/bin/env python3
"""Build a review manifest from an exact-target application's artifacts.

Does not compile, sign, upload or infer a board profile. The operator supplies
an already reviewed board-profile ID and ET-Core hello firmware version.
"""
import argparse
import hashlib
import importlib
import json
from pathlib import Path
import sys
import types

root=Path(__file__).resolve().parents[1]
pkg=types.ModuleType('etcore_package_tool');pkg.__path__=[str(root/'homeassistant/custom_components/etcore')];sys.modules[pkg.__name__]=pkg
image=importlib.import_module(pkg.__name__+'.ota_image')


def build_manifest(application,partitions,board_id,firmware):
    for value in [board_id,firmware]:
        if not isinstance(value,str) or not 1<=len(value)<=96 or any(ord(c)<32 for c in value):
            raise ValueError('Reviewed board ID and firmware version required')
    if len(partitions)!=0xC00 or partitions[:2]!=b'\xaa\x50':
        raise ValueError('Use the exact 3072-byte generated partition-table binary')
    app=image.inspect_image(application)
    return {'schema':'etcore-ota-package/v1','board_id':board_id,
            'partition_sha256':hashlib.sha256(partitions).hexdigest(),
            'image_sha256':app.sha256,'app_version':app.app_version,'project':app.project,'etcore_firmware':firmware}


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('image',type=Path);p.add_argument('partitions',type=Path)
    p.add_argument('--board-id',required=True);p.add_argument('--firmware-version',required=True)
    p.add_argument('--output',required=True,type=Path);args=p.parse_args()
    with args.image.open('rb') as f:data=f.read(image.MAX_IMAGE+1)
    with args.partitions.open('rb') as f:parts=f.read(3073)
    manifest=build_manifest(data,parts,args.board_id,args.firmware_version)
    with args.output.open('x') as f:json.dump(manifest,f,indent=2);f.write('\n')
    print('Build manifest created. Review it with the exact board configuration before uploading.')

if __name__=='__main__':main()
