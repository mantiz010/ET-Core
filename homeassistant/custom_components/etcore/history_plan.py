"""Recorder metadata name rotations; never delete or merge history rows."""

def preserve_canonical(names: dict[str,int], canonical: str, original_metadata_id: int,
                       archive: str) -> list[tuple[str,str]]:
    """Plan against a recorder-thread snapshot after registry rename events.

    The caller executes the returned renames in order, on the recorder thread,
    after validating the snapshot and persisting a journal. Each rename must
    use the recorder's metadata manager so its caches are invalidated normally.
    State metadata and statistics metadata need separate snapshots and journals.
    """
    owners=[name for name,metadata_id in names.items() if metadata_id==original_metadata_id]
    if len(owners)!=1:raise ValueError('Original history metadata is missing or ambiguous')
    source=owners[0]
    if source==canonical:return []
    if archive in names or archive in {canonical,source}:raise ValueError('History archive identity is occupied')
    moves=[]
    if canonical in names:moves.append((canonical,archive))
    moves.append((source,canonical))
    return moves
