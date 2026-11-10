"""Firmware evidence tracker; consume messages accepted by the encrypted hub only.

This model never downloads firmware or initiates an update. A separate reviewed
operation must verify target, image hash, compatibility and owner authorisation.
"""
from dataclasses import dataclass
import re

TOKEN = re.compile(r'[A-Za-z0-9_.+-]{1,80}\Z')
HASH = re.compile(r'[a-f0-9]{64}\Z')


def token(value: str) -> str:
    if not isinstance(value,str) or not TOKEN.fullmatch(value):
        raise ValueError('Invalid firmware identifier')
    return value


@dataclass(frozen=True)
class UpdateRequest:
    request_id: str
    target_version: str
    image_sha256: str
    original_boot: str


class FirmwareStatus:
    def __init__(self):
        self.current_version: str | None = None
        self.boot: str | None = None
        self.ota_ready = False
        self.request: UpdateRequest | None = None
        self.phase = 'idle'
        self.progress: int | None = None
        self.failure_code: str | None = None

    def hello(self, *, version: str, boot: str, ota_ready: bool) -> None:
        token(version);token(boot)
        if not isinstance(ota_ready,bool):raise ValueError('OTA readiness must be boolean')
        self.current_version,self.boot,self.ota_ready = version,boot,ota_ready
        request=self.request
        if request and self.phase in {'requested','installing','rebooting'} and boot!=request.original_boot:
            if version==request.target_version:
                self.phase,self.progress,self.failure_code='succeeded',100,None
            else:
                self.phase,self.failure_code='failed','unexpected_version_after_reboot'

    def begin(self, request_id: str, target_version: str, image_sha256: str) -> UpdateRequest:
        token(request_id);token(target_version)
        if not isinstance(image_sha256,str) or not HASH.fullmatch(image_sha256):
            raise ValueError('A validated image SHA256 is required')
        if not self.ota_ready or self.boot is None:raise ValueError('OTA not proven ready')
        if self.phase in {'requested','installing','rebooting'}:raise ValueError('Update already active')
        if self.current_version==target_version:raise ValueError('Version is already installed')
        self.request=UpdateRequest(request_id,target_version,image_sha256,self.boot)
        self.phase,self.progress,self.failure_code='requested',0,None
        return self.request

    def report(self, request_id: str, *, phase: str, progress: int | None = None,
               failure_code: str | None = None) -> bool:
        if self.request is None or request_id!=self.request.request_id:return False
        if phase not in {'installing','rebooting','failed'}:raise ValueError('Unsupported update phase')
        if self.phase in {'succeeded','failed'}:return False
        if progress is not None and (type(progress) is not int or not 0<=progress<=100):
            raise ValueError('Invalid progress')
        if progress is not None and self.progress is not None and progress<self.progress:
            return False
        if self.phase=='rebooting' and phase=='installing':return False
        if phase=='failed':
            token(failure_code)
        elif failure_code is not None:raise ValueError('Failure code on a nonfailure report')
        self.phase,self.failure_code=phase,failure_code
        if progress is not None:self.progress=progress
        return True
