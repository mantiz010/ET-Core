"""Pure health evidence model; timestamps use the hub's monotonic clock."""
from dataclasses import dataclass
from enum import Enum
import math


class HealthReason(str, Enum):
    UNKNOWN = 'unknown'
    ONLINE = 'online'
    WIFI_DISCONNECTED = 'wifi_disconnected'
    GATEWAY_OFFLINE = 'gateway_offline'
    TRANSPORT_OFFLINE = 'transport_offline'
    STALE_READING = 'stale_reading'
    COMMAND_FAILED = 'command_failed'


@dataclass(frozen=True)
class Health:
    available: bool
    reason: HealthReason
    age: float | None = None


def _number(value: object) -> float:
    if isinstance(value, bool) or not isinstance(value, (float, int)):
        raise ValueError('Expected a finite monotonic timestamp or duration')
    try:
        result = float(value)
    except OverflowError as exc:
        raise ValueError('Timestamp out of range') from exc
    if not math.isfinite(result) or result < 0:
        raise ValueError('Timestamp out of range')
    return result


def health(*, now: float, online: bool, last_reading: float | None = None,
           stale_after: float | None = None, gateway_online: bool | None = None,
           wifi_connected: bool | None = None, command_failed: bool = False) -> Health:
    """A lease proves transport, not fresh readings or successful commands.

    Wi-Fi failure is reported only when explicit device/network evidence exists.
    A failed command degrades health without making an otherwise live entity
    unavailable. Missing first readings are unknown, rather than numeric zero.
    """
    now = _number(now)
    ttl = _number(stale_after) if stale_after is not None else None
    seen = _number(last_reading) if last_reading is not None else None
    if ttl == 0:
        raise ValueError('Freshness duration must be positive')
    if seen is not None and seen > now:
        raise ValueError('Reading timestamp belongs to a different clock epoch')
    for flag in (online, command_failed):
        if not isinstance(flag, bool):
            raise ValueError('Health flags must be booleans')
    for flag in (gateway_online, wifi_connected):
        if flag is not None and not isinstance(flag, bool):
            raise ValueError('Optional health evidence must be boolean')
    age = now - seen if seen is not None else None
    if gateway_online is False:
        return Health(False, HealthReason.GATEWAY_OFFLINE, age)
    if wifi_connected is False:
        return Health(False, HealthReason.WIFI_DISCONNECTED, age)
    if not online:
        return Health(False, HealthReason.TRANSPORT_OFFLINE, age)
    if ttl is not None and age is None:
        return Health(False, HealthReason.UNKNOWN)
    if ttl is not None and age >= ttl:
        return Health(False, HealthReason.STALE_READING, age)
    if command_failed:
        return Health(True, HealthReason.COMMAND_FAILED, age)
    return Health(True, HealthReason.ONLINE, age)
