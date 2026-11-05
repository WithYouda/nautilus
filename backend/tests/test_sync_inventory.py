"""Admission uses physical stores; unsent input never becomes sync content."""
import json
import threading
from types import SimpleNamespace

import pytest

from app.sync_inventory import collect_inventory,inventory_from_values
from app.sync_registry import SyncRegistryError,prepare_setting_export,setting_definition


def credentials():
    return SimpleNamespace(_lock=threading.RLock(),_load=lambda:{'provider:p':'SYNTHETIC-PRIVATE-KEY'})


def key(kind='conversation',*extra):
    return 'nautilus.device-draft:'+json.dumps(['owner',kind,*(extra or ('id',))],separators=(',',':'))


def test_actual_drafts_include_nested_paths_but_never_values_or_export():
    value={'text':'SYNTHETIC-UNSENT-TEXT','pendingText':'pending text','publicQuery':'a query',
           'pending':{'clientMessageId':'request','modelConfigToken':'SYNTHETIC-TOKEN',
                      'modelOverride':{'reasoning':{'mode':'budget','budget_tokens':1024}},
                      'sourceScope':{'mode':'reference','version_ids':['version']},
                      'search':{'mode':'external','ui_locale':'zh-CN','parameters':{'includeDomains':['example.test']}}}}
    native={key():json.dumps(value),key('edit-discussion'):'null',key('attachments-conversation'):json.dumps({'ids':['version'],'unselected':[]})}
    browser={'local_storage':inventory_from_values({key('entry',False,'task','task',None):json.dumps(value)}),'session_storage':{}}
    result=collect_inventory(credentials(),browser=browser,android_drafts=native)
    assert result['android_device_drafts'][key('edit-discussion')]==['$']
    assert 'pending.sourceScope.version_ids[]' in result['android_device_drafts'][key()]
    assert 'pending.search.ui_locale' in result['android_device_drafts'][key()]
    assert all(text not in json.dumps(result) for text in ['SYNTHETIC-UNSENT-TEXT','SYNTHETIC-TOKEN','SYNTHETIC-PRIVATE-KEY','example.test'])
    for store in ('local_storage','android_device_drafts'):
        with pytest.raises(SyncRegistryError,match='excluded_export_setting'):prepare_setting_export(store,key(),value)


def test_interactive_progress_and_pending_attempts_stay_device_local():
    values = {key(kind): json.dumps({'text': 'PRIVATE-INTERACTIVE-DRAFT'})
              for kind in ('interactive-conversation', 'interactive-discussion', 'interactive-index')}
    values[key()] = json.dumps({'text': '', 'pending': {'interactiveAttemptJson': '{"explanation":"PRIVATE-ATTEMPT"}'}})
    values[key('discussion')] = json.dumps({'text': '', 'request': {'snapshot': {'interactiveAttemptJson': '{"prediction":"PRIVATE-PREDICTION"}'}}})
    result = collect_inventory(credentials(), browser={'local_storage': inventory_from_values(values), 'session_storage': {}}, android_drafts=values)
    assert 'PRIVATE-' not in json.dumps(result)
    for store in ('local_storage', 'android_device_drafts'):
        for name, raw in values.items():
            assert setting_definition(store, name)['classification'] == 'device_local'
            with pytest.raises(SyncRegistryError, match='excluded_export_setting'):
                prepare_setting_export(store, name, json.loads(raw))


@pytest.mark.parametrize('kind,parts',[('future-draft',()),('conversation',('id','extra')),('entry',(False,'future',None,None)),('entry',('false','task',None,None))])
def test_unknown_or_malformed_draft_kinds_cannot_hide_under_a_known_prefix(kind,parts):
    with pytest.raises(SyncRegistryError,match='unclassified_setting'):
        setting_definition('android_device_drafts',key(kind,*parts))


@pytest.mark.parametrize('store',['local_storage','android_device_drafts'])
def test_unknown_nested_draft_field_blocks_admission(store):
    value={key():json.dumps({'text':'','pending':{'search':{'parameters':{'future_secret':'DO-NOT-PRINT'}}}})}
    browser={'local_storage':inventory_from_values(value) if store=='local_storage' else {},'session_storage':{}}
    with pytest.raises(SyncRegistryError,match='unclassified_setting_field') as caught:
        collect_inventory(credentials(),browser=browser,android_drafts=value if store=='android_device_drafts' else {})
    assert 'DO-NOT-PRINT' not in str(caught.value)


def test_missing_stores_and_unknown_actual_keys_are_not_treated_as_empty():
    with pytest.raises(SyncRegistryError,match='client_inventory_required'):
        collect_inventory(credentials(),browser={},android_drafts={})
    with pytest.raises(SyncRegistryError,match='invalid_setting_inventory'):
        collect_inventory(credentials(),browser={'local_storage':{},'session_storage':{}},android_drafts=None)
    with pytest.raises(SyncRegistryError,match='unclassified_setting'):
        collect_inventory(credentials(),browser={'local_storage':{'future-setting':['$']},'session_storage':{}},android_drafts={})


def test_learning_session_classifies_real_nested_state_without_an_opaque_bypass():
    session={'pending':{'clientMessageId':'request','search':{'mode':'external','ui_locale':'zh-CN'},'modelOverride':{'reasoning':{'mode':'off'}}},
             'draftConfig':{'providerProfileId':'profile','providerModelId':'model'},
             'learningBrief':{'session_id':'session','path_anchor':{'paths':{'message':'leaf'}}}}
    browser={'local_storage':{},'session_storage':inventory_from_values({'nautilus.ai.learning-room':json.dumps(session)})}
    assert collect_inventory(credentials(),browser=browser,android_drafts={})['session_storage']
    session['learningBrief']['path_anchor']['future_secret']='SYNTHETIC'
    browser['session_storage']=inventory_from_values({'nautilus.ai.learning-room':json.dumps(session)})
    with pytest.raises(SyncRegistryError,match='unclassified_setting_field'):
        collect_inventory(credentials(),browser=browser,android_drafts={})


def test_archived_browser_state_stays_local_and_retains_original_field_validation():
    archive='nautilus.legacy-browser-entry:'+'a'*64
    source='nautilus.legacy-browser-source:'+'b'*64
    entry={'origin':'http://127.0.0.1:5188','key':key(),'value':json.dumps({'text':'SYNTHETIC-OLD-DRAFT'})}
    native={archive:json.dumps(entry),source:json.dumps({'origin':entry['origin'],'entries':['a'*64],'complete':True})}
    browser={'local_storage':{},'session_storage':{}}
    value=collect_inventory(credentials(),browser=browser,android_drafts=native)
    assert 'SYNTHETIC-OLD-DRAFT' not in json.dumps(value)
    assert set(value['android_device_drafts'][archive])=={'origin','key','value'}
    with pytest.raises(SyncRegistryError,match='excluded_export_setting'):
        prepare_setting_export('android_device_drafts',archive,entry)
    entry['value']=json.dumps({'text':'','pending':{'future_secret':'DO-NOT-EXPORT'}})
    native[archive]=json.dumps(entry)
    with pytest.raises(SyncRegistryError,match='unclassified_setting_field'):
        collect_inventory(credentials(),browser=browser,android_drafts=native)
