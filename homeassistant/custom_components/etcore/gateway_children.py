"""Validated child registry owned by one authenticated gateway session."""
from dataclasses import dataclass, field
import math
import re
from .device_health import health, Health

ID = re.compile(r'[A-Za-z0-9_-]{1,48}\Z')
DOMAINS = {'sensor', 'binary_sensor', 'switch', 'light', 'fan', 'number',
           'cover', 'climate', 'lock', 'button', 'select', 'text', 'media_player'}


def identity(gateway: str, child: str) -> str:
    if not isinstance(gateway, str) or not ID.fullmatch(gateway):
        raise ValueError('Invalid gateway identity')
    if not isinstance(child, str) or not ID.fullmatch(child):
        raise ValueError('Invalid child identity')
    # Length prefix prevents collisions between IDs containing underscores.
    return f'gateway_{len(gateway)}_{gateway}_{child}'


@dataclass
class Child:
    gateway_id: str
    child_id: str
    name: str
    device_class: str
    stale_after: float
    last_reading: float | None = None
    values: dict = field(default_factory=dict)

    @property
    def unique_id(self) -> str:
        return identity(self.gateway_id, self.child_id)

    def status(self, now: float, gateway_online: bool) -> Health:
        return health(now=now, online=True, gateway_online=gateway_online,
                      last_reading=self.last_reading, stale_after=self.stale_after)


class Children:
    MAX_CHILDREN = 64

    def __init__(self, gateway_id: str):
        identity(gateway_id, 'validation')
        self.gateway_id = gateway_id
        self.children: dict[str, Child] = {}

    def discover(self, payload: dict) -> Child:
        if not isinstance(payload, dict):
            raise ValueError('Child metadata must be an object')
        child_id = payload.get('id')
        identity(self.gateway_id, child_id)
        name, cls, ttl = payload.get('name'), payload.get('class'), payload.get('stale_after')
        if not isinstance(name, str) or not name.strip() or len(name.encode()) > 128:
            raise ValueError('Invalid child name')
        if not isinstance(cls, str) or len(cls) > 80 or cls.split('.')[0] not in DOMAINS:
            raise ValueError('Unsupported child class')
        if isinstance(ttl, bool) or not isinstance(ttl, (int, float)) or not 1 <= ttl <= 86400:
            raise ValueError('Freshness must be between 1 and 86400 seconds')
        previous = self.children.get(child_id)
        if previous:
            if previous.device_class != cls:
                raise ValueError('Child class changes require explicit migration')
            previous.name, previous.stale_after = name, float(ttl)
            return previous
        if len(self.children) >= self.MAX_CHILDREN:
            raise ValueError('Gateway child capacity exceeded')
        child = Child(self.gateway_id, child_id, name, cls, float(ttl))
        self.children[child_id] = child
        return child

    def report(self, child_id: str, values: dict, now: float) -> Child:
        child = self.children.get(child_id)
        if child is None:
            raise ValueError('Undiscovered child')
        if not isinstance(values, dict) or not 1 <= len(values) <= 32:
            raise ValueError('Invalid child report')
        if isinstance(now, bool) or not isinstance(now, (int, float)) or not math.isfinite(now) or now < 0:
            raise ValueError('Invalid receive timestamp')
        if child.last_reading is not None and now < child.last_reading:
            raise ValueError('Receive clock moved backwards')
        for key, value in values.items():
            if not isinstance(key, str) or not ID.fullmatch(key):
                raise ValueError('Invalid metric identity')
            if value is not None and not isinstance(value, (str, int, float, bool)):
                raise ValueError('Report values must be scalar')
            if isinstance(value, str) and len(value.encode()) > 512:
                raise ValueError('Reported text too long')
            if isinstance(value, (float, int)) and not isinstance(value, bool):
                try:
                    if not math.isfinite(value):raise ValueError('Nonfinite reading')
                except OverflowError as exc:raise ValueError('Oversized reading') from exc
        child.values = dict(values)
        child.last_reading = float(now)
        return child
