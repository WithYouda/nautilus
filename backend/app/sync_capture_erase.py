"""Erase captured payloads using the existing material purge's confirmed closure.

Only local managed copies are handled here. Remote fencing/receipts and transport
of redaction proofs remain S4 work; a local cleanup is not an all-device ack.
"""
from __future__ import annotations

import hashlib

from .sync_canonical import encode
from .sync_storage import SyncStorageError


def erase_capture(connection, owner, material_ids, *, source_run_ids=(), source_run_roots=None):
    c=connection
    if not c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='sync_revision'").fetchone():
        return 0
    if not c.in_transaction:
        raise SyncStorageError("sync_erase_requires_transaction")
    if (c.execute("SELECT 1 FROM sync_inbox WHERE applied=0 LIMIT 1").fetchone()
            or c.execute("SELECT 1 FROM sync_group WHERE state='planned' LIMIT 1").fetchone()
            or c.execute("SELECT 1 FROM sync_payload_use WHERE finalized=0 LIMIT 1").fetchone()
            or c.execute("SELECT 1 FROM sync_payload p WHERE NOT EXISTS (SELECT 1 FROM sync_payload_use u WHERE u.sha256=p.sha256) LIMIT 1").fetchone()):
        raise SyncStorageError("sync_pending_data_purge_unimplemented")
    if c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='sync_receive_group'").fetchone():
        if c.execute("SELECT 1 FROM sync_receive_group WHERE state!='applied' LIMIT 1").fetchone() or c.execute("SELECT 1 FROM sync_receive_blob LIMIT 1").fetchone():
            raise SyncStorageError("sync_pending_data_purge_unimplemented")
    if c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='sync_local_group'").fetchone():
        if c.execute("SELECT 1 FROM sync_local_group WHERE state='planned' LIMIT 1").fetchone() or c.execute('SELECT 1 FROM sync_settings_file_plan LIMIT 1').fetchone():
            raise SyncStorageError('sync_pending_data_purge_unimplemented')
    has_index=c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='sync_lineage'").fetchone()
    if not has_index:
        if c.execute("SELECT 1 FROM sync_revision LIMIT 1").fetchone():
            raise SyncStorageError("sync_purge_adapter_missing")
        return 0
    identity=c.execute("SELECT workspace_id FROM sync_identity WHERE singleton=1").fetchone()
    mapping=c.execute("SELECT workspace_owner FROM sync_owner_map WHERE local_owner=?",(owner,)).fetchone()
    if identity is None or mapping is None:
        if c.execute("SELECT 1 FROM sync_revision LIMIT 1").fetchone():
            raise SyncStorageError("sync_purge_owner_unmapped")
        return 0
    # Old/unclassified recovery plans must not be silently left containing text.
    if c.execute("SELECT 1 FROM sync_revision r LEFT JOIN sync_object_owner o ON o.kind=r.kind AND o.object_id=r.object_id WHERE o.owner_id IS NULL LIMIT 1").fetchone():
        raise SyncStorageError("sync_purge_provenance_incomplete")
    doomed={}
    for material_id in material_ids:
        for row in c.execute("""SELECT r.revision_id,r.kind,r.object_id FROM sync_revision r JOIN sync_lineage l ON l.revision_id=r.revision_id
            WHERE l.owner_id=? AND l.root_kind='material_root' AND l.root_id=?""",(owner,material_id)):
            doomed[row[0]]=(row[1],row[2],material_id)
    # Legacy domain erasure can discover a dependency not yet represented by a
    # snapshot. The typed run id is part of its actual, recomputed closure.
    for run_id in source_run_ids:
        for row in c.execute("""SELECT r.revision_id,r.kind,r.object_id FROM sync_revision r JOIN sync_object_owner o
            ON o.kind=r.kind AND o.object_id=r.object_id WHERE o.owner_id=? AND r.kind='ordinary_answer' AND r.object_id=?""",(owner,run_id)):
            if row[0] not in doomed:
                root=(source_run_roots or {}).get(run_id)
                if root not in material_ids:
                    raise SyncStorageError("sync_purge_lineage_missing")
                doomed[row[0]]=(row[1],row[2],root)
    groups=set();hashes=set()
    for rid,(kind,object_id,root) in doomed.items():
        purge_id=hashlib.sha256(b"nautilus/local-material-purge/3\0"+encode([identity[0],mapping[0],root])).hexdigest()
        for row in c.execute("SELECT actor_id,partition,seq,group_id FROM sync_journal WHERE revision_id=?",(rid,)).fetchall():
            proof=dict(workspace_id=identity[0],position=dict(stream=dict(actor_id=row[0],partition=row[1]),seq=row[2]),group_id=row[3],revision_id=rid,
                       object=dict(kind=kind,object_id=object_id),purge_id=purge_id,lineage_path=[dict(kind="material_root",object_id=root),dict(kind=kind,object_id=object_id)],
                       group_member_index=c.execute("SELECT count(*) FROM sync_journal WHERE group_id=? AND seq<?",(row[3],row[2])).fetchone()[0])
            c.execute("INSERT OR REPLACE INTO sync_redaction VALUES (?,?,?,?)",(row[0],row[1],row[2],encode(proof).decode()))
            # Retain position/digest only. The body-bearing encrypted envelope is
            # removed too; absence is explained by the redaction row, not a hole.
            c.execute("UPDATE sync_journal SET change_cipher=X'' WHERE actor_id=? AND partition=? AND seq=?",(row[0],row[1],row[2]))
            groups.add(row[3])
        hashes.update(row[0] for row in c.execute("SELECT sha256 FROM sync_payload_use WHERE revision_id=?",(rid,)))
        c.execute("DELETE FROM sync_payload_use WHERE revision_id=?",(rid,))
        c.execute("DELETE FROM sync_head WHERE revision_id=?",(rid,))
        if c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='sync_selected'").fetchone():
            c.execute("DELETE FROM sync_selected WHERE revision_id=?",(rid,))
        c.execute("DELETE FROM sync_revision WHERE revision_id=?",(rid,))
        c.execute("DELETE FROM sync_lineage WHERE revision_id=?",(rid,))
    for sha in hashes:
        c.execute("DELETE FROM sync_payload WHERE sha256=? AND NOT EXISTS (SELECT 1 FROM sync_payload_use WHERE sha256=?)",(sha,sha))
    for group in groups:
        # Until S4's mixed-group disposal contract is implemented, the remaining
        # group stays unavailable for transfer. Never retain a recoverable plan.
        c.execute("UPDATE sync_group SET plan_cipher=X'' WHERE group_id=?",(group,))
    return len(doomed)
