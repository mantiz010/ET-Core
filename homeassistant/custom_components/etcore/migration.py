"""Explicit, guarded registry handovers; no discovery-triggered mutation."""
from copy import deepcopy
from dataclasses import dataclass
import re
from typing import Protocol

ENTITY = re.compile(r'[a-z_]+\.[a-z0-9_]+\Z')


class Registry(Protocol):
    def snapshot(self, entity_id: str) -> dict | None: ...
    def update(self, entity_id: str, **changes) -> None: ...


@dataclass(frozen=True)
class MigrationPlan:
    original: str
    candidate: str
    backup: str
    original_snapshot: dict
    candidate_snapshot: dict


def plan(registry: Registry, original: str, candidate: str) -> MigrationPlan:
    if not all(isinstance(v,str) and ENTITY.fullmatch(v) for v in (original,candidate)):
        raise ValueError('Invalid entity identity')
    if original == candidate or original.split('.')[0] != candidate.split('.')[0]:
        raise ValueError('Migration requires distinct entities in the same domain')
    backup = original + '_mqtt_backup'
    old, new = registry.snapshot(original), registry.snapshot(candidate)
    if not old or not new or registry.snapshot(backup) is not None:
        raise ValueError('Missing entities or occupied backup identity')
    if old.get('platform') not in {'mqtt','mqtt_media_player'} or new.get('platform') != 'etcore':
        raise ValueError('Expected MQTT source and native ET-Core destination')
    if old.get('disabled_by') is not None or new.get('disabled_by') is not None:
        raise ValueError('Both migration entities must be enabled')
    if not old.get('unique_id') or not new.get('unique_id'):
        raise ValueError('Stable registry identities are required')
    return MigrationPlan(original,candidate,backup,deepcopy(old),deepcopy(new))


def _renamed(snapshot: dict, entity_id: str, **changes) -> dict:
    return {**snapshot,'entity_id':entity_id,**changes}


def apply(registry: Registry, migration: MigrationPlan) -> None:
    """Caller must persist the plan before this explicit operation.

    Entity ID preservation retains dashboard references and HA history continuity;
    unique IDs, registry IDs, device associations and statistics metadata are not
    copied between unrelated integration records. No storage files are rewritten.
    """
    p=migration
    if (registry.snapshot(p.original)!=p.original_snapshot or
        registry.snapshot(p.candidate)!=p.candidate_snapshot or registry.snapshot(p.backup) is not None):
        raise ValueError('Registry changed since migration review')
    registry.update(p.original,new_entity_id=p.backup,disabled_by='user')
    try:
        registry.update(p.candidate,new_entity_id=p.original)
    except Exception as original_error:
        try:
            registry.update(p.backup,new_entity_id=p.original,disabled_by=p.original_snapshot.get('disabled_by'))
        except Exception as rollback_error:
            raise RuntimeError('Handover and rollback failed; inspect saved registry plan') from rollback_error
        raise original_error


def rollback(registry: Registry, migration: MigrationPlan) -> None:
    p=migration
    expected_old=_renamed(p.original_snapshot,p.backup,disabled_by='user')
    expected_new=_renamed(p.candidate_snapshot,p.original)
    if (registry.snapshot(p.backup)!=expected_old or registry.snapshot(p.original)!=expected_new
        or registry.snapshot(p.candidate) is not None):
        raise ValueError('Registry changed after handover; rollback requires review')
    registry.update(p.original,new_entity_id=p.candidate)
    try:
        registry.update(p.backup,new_entity_id=p.original,disabled_by=p.original_snapshot.get('disabled_by'))
    except Exception:
        registry.update(p.candidate,new_entity_id=p.original)
        raise
