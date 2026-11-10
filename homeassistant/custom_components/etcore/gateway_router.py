"""Child envelope routing after the parent hub validates encryption/session/replay."""
from .gateway_children import Children, identity


class GatewayRouter:
    def __init__(self, parent, emit, clock):
        self.parent,self.emit,self.clock=parent,emit,clock
        self.registries={}
        self.devices={}
        self.routes={}

    def receive(self, message):
        gateway=message.get('id');info=self.parent.devices.get(gateway,{})
        if message.get('class')!='bridge.gateway' or message.get('type')!='state':return
        if not self.parent.psk_hex or not info.get('online'):return
        payload=message.get('payload')
        if not isinstance(payload,dict):return
        kind=payload.get('kind')
        if kind not in {'child_hello','child_state'}:return
        registry=self.registries.get(gateway)
        try:
            if registry is None:registry=Children(gateway)
            if kind=='child_hello':
                metadata=payload.get('child');child=registry.discover(metadata)
                hello=dict(metadata)
            else:
                child=registry.report(payload.get('child_id'),payload.get('values'),self.clock())
                hello=None
        except (ValueError,TypeError):return
        self.registries[gateway]=registry
        uid=identity(gateway,child.child_id)
        # Virtual namespace must never override an independently leased device.
        if uid in getattr(self.parent,'_devices',self.parent.devices):return
        existing=self.devices.get(uid,{})
        self.routes[uid]=(gateway,child.child_id)
        health=child.status(self.clock(),bool(info.get('online')))
        self.devices[uid]={**existing,'id':uid,'class':child.device_class,'name':child.name,
                           'boot':info.get('boot'),'online':health.available,
                           'gateway_id':gateway,'child_id':child.child_id,'health_reason':health.reason.value}
        if hello is not None:self.devices[uid]['hello']=hello
        else:self.devices[uid]['state']=dict(child.values)
        self.emit({'id':uid,'class':child.device_class,'type':'hello' if hello is not None else 'state',
                   'payload':hello if hello is not None else dict(child.values)})

    def refresh(self):
        changed=[]
        for uid,(gateway,child_id) in self.routes.items():
            child=self.registries[gateway].children[child_id]
            status=child.status(self.clock(),bool(self.parent.devices.get(gateway,{}).get('online')))
            info=self.devices[uid]
            parent_boot=self.parent.devices.get(gateway,{}).get('boot')
            if info.get('boot')!=parent_boot:
                child.last_reading=None;child.values.clear()
                info['boot']=parent_boot;info['state']={}
                status=child.status(self.clock(),bool(self.parent.devices.get(gateway,{}).get('online')))
                self.emit({'id':uid,'class':child.device_class,'type':'hello','payload':info.get('hello',{})})
            if info['online']!=status.available or info['health_reason']!=status.reason.value:
                info['online'],info['health_reason']=status.available,status.reason.value
                changed.append(uid)
        return changed

    def send_command(self, uid, device_class, payload):
        self.refresh()
        if uid not in self.routes or not self.devices[uid]['online']:
            raise ValueError('Child is unavailable')
        if self.devices[uid]['class']!=device_class:raise ValueError('Child class mismatch')
        gateway,child=self.routes[uid]
        self.parent.send_command(gateway,'bridge.gateway',{'op':'child_command','child_id':child,
                                                          'class':device_class,'command':dict(payload)})

    def forget(self, uid):
        route=self.routes.pop(uid,None)
        if route is None:return False
        gateway,child=route
        self.devices.pop(uid,None)
        self.registries[gateway].children.pop(child,None)
        return True

    def forget_gateway(self,gateway):
        removed=[uid for uid,route in self.routes.items() if route[0]==gateway]
        for uid in removed:self.forget(uid)
        self.registries.pop(gateway,None)
        return removed
