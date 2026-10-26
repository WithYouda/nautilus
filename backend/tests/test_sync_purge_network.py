"""Actual three-child transport, delayed purge and historical holder edges."""
import pytest

from app.sync_transport import Grant
from test_sync_capture import completed_source
from test_sync_transport_e2e import network,peer_id


def grant(node,other,pair):
    return Grant(peer_id(other),other['info']['address'],pair,node['runtime'].workspace,frozenset({'workspace-owner'}),True,True)


@pytest.mark.asyncio
async def test_abc_late_edit_purge_revocation_and_transitive_receipts(tmp_path):
    async with network(tmp_path,('A','B','C'),edges=[('A','B')]) as (a,b,c):
        chat,material,run=completed_source(a['client'],a['identity'])
        await b['exchange'].sync(peer_id(a))
        ab=next(iter(b['host'].grants.values()))
        await b['transport'].set_grants([ab,grant(b,c,'BC')])
        await c['transport'].set_grants([grant(c,b,'BC')])
        await c['exchange'].sync(peer_id(b))
        assert peer_id(c) not in a['host'].purges.ledger.members()['devices']
        # B edits while A cannot know B's newly paired C. The later revision is
        # a descendant of the same material and must be erased on reconnect.
        b['client'].app.state.conversations.record_help_display(b['identity']['id'],chat,run['response_message_id'],7)
        coordinator=a['host'].purges
        preview=coordinator.preview_material(a['identity'],material['material_id'])
        status=coordinator.purge_material(a['identity'],material['material_id'],confirmed_digest=preview['digest'])
        purge_id=status['purge_id']
        assert status['devices']=={peer_id(a):'erased',peer_id(b):'pending'}
        await b['exchange'].sync(peer_id(a))
        assert coordinator.ledger.status(purge_id)['devices'][peer_id(c)]=='pending'
        assert not coordinator.ledger.status(purge_id)['complete']
        assert b['runtime'].databases['main'].fetchone('SELECT content FROM message WHERE id=?',(run['response_message_id'],))[0]==''
        # Revocation cannot shrink the target list or claim the detached copy.
        await b['transport'].set_grants([ab])
        status=b['host'].purges.ledger.status(purge_id,reachable_devices={peer_id(a)})
        assert status['devices'][peer_id(c)]=='unreachable' and not status['complete']
        await b['transport'].set_grants([ab,grant(b,c,'BC-new')])
        await c['transport'].set_grants([grant(c,b,'BC-new')])
        await c['exchange'].sync(peer_id(b))
        assert c['runtime'].databases['main'].fetchone('SELECT content FROM message WHERE id=?',(run['response_message_id'],))[0]==''
        await b['exchange'].sync(peer_id(a))
        assert coordinator.ledger.status(purge_id)['complete']
        for node in (a,b,c):
            for store in node['runtime'].stores.values():
                for raw, in store.db.fetchall('SELECT content_cipher FROM sync_payload'):
                    assert b'ERASABLE' not in store.cipher.open(raw)
                assert store.db.fetchone('SELECT count(*) FROM sync_receive_blob')[0]==0
