"""On-device compatibility probe. Only this check app's synthetic workspace is used."""
import asyncio
import importlib
import json
import os
import sqlite3
import ssl
import sys
import time
from pathlib import Path


def saf_adapter(platform):
    """Fixed synthetic tree only, with bounded metadata-only failure diagnostics."""
    import android_vault
    tree='content://com.android.externalstorage.documents/tree/primary%3ADocuments%2FNautilus-SAF-Check'
    result={'valid_tree':android_vault.valid_tree(tree),'stage':'native_path','checked_at_ns':time.time_ns()}
    try:
        expected=str(platform.expectedPath(tree))
        result['permitted']=bool(platform.permitted(tree))
        result['stage']='native_open'
        fd=int(platform.open(tree,''))
        try:
            result['path_matches']=os.readlink(f'/proc/self/fd/{fd}')==expected
            a,b=os.fstat(fd),os.lstat(expected)
            result['device_matches']=a.st_dev==b.st_dev
            result['inode_matches']=a.st_ino==b.st_ino
        finally:os.close(fd)
        result['stage']='adapter'
        with android_vault.AndroidVault(tree,platform) as vault:
            failures=[]
            paths=vault.notes(failures)
            result['notes']=paths
            result['failures']=len(failures)
            result['reads']={path:{k:v for k,v in vault.read(path).items() if k!='raw'} for path in paths}
        result['stage']='complete'
    except Exception as error:
        result['error_type']=type(error).__name__
        result['error_code']=getattr(error,'code',None)
        result['errno']=getattr(error,'errno',None)
    return json.dumps(result)


def saf_fd(descriptor, directory):
    """Inspect only a fixed synthetic SAF directory; borrowed FD remains Java-owned."""
    import stat
    result={'directory':stat.S_ISDIR(os.fstat(descriptor).st_mode)}
    actual=os.readlink(f'/proc/self/fd/{descriptor}')
    expected='/storage/emulated/0/Documents/Nautilus-SAF-Check'+('' if directory else '/note.md')
    result['fd_path_matches']=actual==expected
    try:
        result['path_lstat_available']=stat.S_ISDIR(os.lstat(expected).st_mode) if directory else stat.S_ISREG(os.lstat(expected).st_mode)
    except OSError as error:result['path_lstat_errno']=error.errno
    if directory:
        try:
            opened=os.open('note.md',os.O_RDONLY|os.O_NOFOLLOW,dir_fd=descriptor)
            try:result['direct_child_read']=os.read(opened,64)==b'Synthetic SAF note\n'
            finally:os.close(opened)
        except OSError as error:result['direct_child_errno']=error.errno
        try:result['scandir_count']=len(list(os.scandir(descriptor)))
        except OSError as error:result['scandir_errno']=error.errno
    else:result['note_read']=os.read(descriptor,64)==b'Synthetic SAF note\n'
    return json.dumps(result)


def fresh_inventory():
    import local_runtime
    from app.sync_storage import SyncStorageError
    state=local_runtime._state
    if state and state.get('stopping'):
        state['thread'].join(10)
        state=local_runtime._state
    if state is None or state.get('stopping'):
        return json.dumps({'ready':False,'error':'runtime_inactive','state_present':state is not None,
                           'thread_alive':bool(state and state['thread'].is_alive()),'checked_at_ns':time.time_ns()})
    cached=len(state.get('settings_inventory',{}).get('local_storage',{}))
    future=asyncio.run_coroutine_threadsafe(local_runtime.fresh_inventory(),state['loop'])
    try:
        actual=future.result(timeout=12)
        result={'ready':True,'keys':{name:len(values) for name,values in actual.items()}}
    except SyncStorageError as error:result={'ready':False,'error':str(error)}
    except TimeoutError:
        future.cancel();result={'ready':False,'error':'bridge_timeout'}
    result['cached_local_keys']=cached
    result['pending_requests']=len(state['inventory_requests'].pending)
    result['checked_at_ns']=time.time_ns()
    return json.dumps(result)


def host_binding():
    """Enroll/reopen this check package's synthetic history only, no peers."""
    import hashlib
    import local_runtime
    from app.sync_host import HostBinding
    from app.sync_canonical import encode
    state=local_runtime._state
    assert state and state.get('inventory_ready')
    application=state['application'];materials=application.state.materials
    def content_fingerprint():
        messages=[list(row) for row in materials.conversations.database.fetchall('SELECT id,content FROM message ORDER BY id')]
        originals=[[row[0],hashlib.sha256(bytes(row[1])).hexdigest()] for row in materials.db.fetchall('SELECT version_id,content FROM learning_material_original WHERE content IS NOT NULL ORDER BY version_id')]
        return hashlib.sha256(encode([messages,originals])).hexdigest(),len(messages),len(originals)
    before=content_fingerprint()
    host=HostBinding(application.state.credentials)
    reopened=application.state.sync_capture is not None
    if not reopened:
        owners=materials.conversations.database.fetchall('SELECT id FROM local_identity')
        assert len(owners)==1
        review=host.review(materials,workspace_id='synthetic-android-workspace',owner_mapping={owners[0][0]:'synthetic-android-owner'})
        application.state.sync_capture=host.confirm(materials,review,confirmed_digest=review.digest)
    record=host.load();assert record['phase']=='active' and record['workspace_id']=='synthetic-android-workspace'
    after=content_fingerprint();assert before==after
    assert application.state.sync_transport is None
    return json.dumps({'checked_at_ns':time.time_ns(),'reopened':reopened,'content_preserved':True,
        'message_count':after[1],'original_count':after[2],'content_sha256':after[0],
        'actor_sha256':hashlib.sha256(record['actor_id'].encode()).hexdigest(),
        'protected_binding_active':True,'transport_disabled':True})


def pairing_ipc(metadata):
    """Two fresh transport children, no business host or persisted pairing."""
    from app.sync_sidecar import Sidecar
    from app.sync_storage import SyncStorageError
    options=json.loads(metadata)
    async def check():
        received=[]
        async def respond(peer,request):
            received.append((peer,request['type']))
            return dict(type='hello',name='Synthetic B',address=b.address,pairing_id='synthetic-pair',workspace_id='synthetic-workspace',owners=['synthetic-owner'])
        a=Sidecar(**options);b=Sidecar(**options,pairing_handler=respond)
        result={'checked_at_ns':time.time_ns(),'python_abi':sys.implementation._multiarch}
        try:
            await a.start(secret=os.urandom(32));await b.start(secret=os.urandom(32))
            request=dict(type='hello',name='Synthetic A',secret='a'*64,address=a.address)
            try:await a.pairing_exchange(b.address,request)
            except SyncStorageError:result['closed_window_rejected']=True
            else:raise AssertionError('unopened pairing accepted')
            await b.pairing_listen(True)
            reply=await a.pairing_exchange(b.address,request)
            assert reply['type']=='hello' and reply['name']=='Synthetic B'
            assert received==[(a.device_id,'hello')]
            result['metadata_roundtrip']=True
            try:await a.connect(b.device_id)
            except SyncStorageError as error:assert str(error)=='sync_sidecar_unauthorized';result['content_still_denied']=True
            else:raise AssertionError('pair metadata granted business access')
            await b.pairing_listen(False)
        finally:
            await a.close();await b.close()
        result['exit_codes']=[a.process.returncode,b.process.returncode]
        result['ipc_removed']=not Path(a.directory.name).exists() and not Path(b.directory.name).exists()
        assert result['exit_codes']==[0,0] and result['ipc_removed']
        return result
    return json.dumps(asyncio.run(check()))


def sync_ipc(metadata):
    """Fixed no-peer process check; never opens an existing business workspace."""
    from types import SimpleNamespace
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
    from app.sync_sidecar import Sidecar
    from app.sync_storage import SyncStorageError
    options = json.loads(metadata)
    async def check():
        secret = os.urandom(32)
        device = Ed25519PrivateKey.from_private_bytes(secret).public_key().public_bytes(Encoding.Raw, PublicFormat.Raw).hex()
        host = SimpleNamespace(grants={}, sessions={}, changed=None, errors={},
                               purges=SimpleNamespace(ledger=SimpleNamespace(device_id=device)))
        result = {'checked_at_ns': time.time_ns(), 'python_abi': sys.implementation._multiarch}
        for label, launch in [('default_owner_rejected', {'executable': options['executable']}),
                              ('wrong_digest_rejected', {**options, 'installed_sha256': '0'*64})]:
            denied = Sidecar(host=host, **launch)
            try:
                await denied.start(secret=secret)
                raise AssertionError(label)
            except SyncStorageError as error:
                expected = 'sync_sidecar_executable_permissions' if label=='default_owner_rejected' else 'sync_sidecar_executable_digest'
                assert str(error)==expected, str(error)
                result[label] = True
            finally:
                await denied.close()
        sidecar = Sidecar(host=host, **options)
        try:
            response = await sidecar.start(secret=secret)
            result['identity_matches'] = response['device_id']==device
            result['child_uid_matches'] = Path('/proc/'+str(sidecar.process.pid)).stat().st_uid==os.getuid()
            result['socket_path_bytes'] = len(os.fsencode(Path(sidecar.directory.name)/'s'))
            await sidecar.request('peers', peers=[])
            result['empty_peer_configuration'] = True
            ipc = Path(sidecar.directory.name)
        finally:
            await sidecar.close()
        result['child_exit'] = sidecar.process.returncode
        result['ipc_removed'] = not ipc.exists()
        assert result['identity_matches'] and result['child_uid_matches'] and result['child_exit']==0 and result['ipc_removed']
        return result
    return json.dumps(asyncio.run(check()))


def registry():
    import hashlib
    from app.sync_registry import load_registry, REGISTRY_PATH
    value = load_registry()
    return json.dumps({'checked_at_ns': time.time_ns(), 'python_abi': sys.implementation._multiarch,
                       'sha256': hashlib.sha256(REGISTRY_PATH.read_bytes()).hexdigest(),
                       'complete_sync_declared': value['complete_sync_supported']})


def run(directory):
    root = Path(directory) / 'synthetic-workspace'
    root.mkdir(exist_ok=True)
    result = {'checked_at_ns': time.time_ns(), 'python_abi': sys.implementation._multiarch, 'python': sys.version.split()[0], 'sqlite': sqlite3.sqlite_version, 'openssl': ssl.OPENSSL_VERSION}
    db = sqlite3.connect(root / 'probe.sqlite3')
    result['json1'] = db.execute("SELECT json_extract('{\"ok\":1}', '$.ok')").fetchone()[0] == 1
    try:
        db.execute('CREATE VIRTUAL TABLE IF NOT EXISTS probe_search USING fts5(content)')
        result['fts5'] = True
    except sqlite3.DatabaseError as error:
        result['fts5'] = str(error)
    db.execute('CREATE TABLE IF NOT EXISTS reopen(value INTEGER)')
    previous = db.execute('SELECT value FROM reopen').fetchone()
    db.execute('DELETE FROM reopen')
    db.execute('INSERT INTO reopen VALUES (?)', (1 + (previous[0] if previous else 0),))
    db.commit()
    result['opens'] = db.execute('SELECT value FROM reopen').fetchone()[0]
    db.close()
    async def tick():
        await asyncio.sleep(0.001)
        return True
    result['asyncio'] = asyncio.run(tick())
    try:
        from app.db import Database
        from app.learning_storage import open_learning_database
        import app
        migrations = Path(app.__file__).parent / 'migrations'
        main = Database(root/'nautilus.sqlite3', migrations)
        learning = open_learning_database(root/'learning.sqlite3')
        result['main_migrations'] = main.fetchone('SELECT COUNT(*) FROM schema_migrations')[0]
        result['learning_migrations'] = learning.fetchone('SELECT COUNT(*) FROM schema_migrations')[0]
        result['foreign_keys'] = all(not database.fetchall('PRAGMA foreign_key_check') for database in (main, learning))
        from app.auth import AuthService
        identity = AuthService(main, 3600).ensure_local_identity()
        marker = root / 'identity-marker'
        result['identity_preserved'] = marker.read_text() == identity['id'] if marker.exists() else None
        marker.write_text(identity['id'])
        main.close(); learning.close()
    except Exception as error:
        result['database_error'] = type(error).__name__ + ': ' + str(error)
    result['dependencies'] = {}
    for name in ('pydantic_core','fastapi','httpx','cryptography','PIL','pypdf','pypdfium2','quickjs','rfc8785'):
        try:
            module = importlib.import_module(name)
            result['dependencies'][name] = getattr(module, '__version__', 'imported')
        except ImportError as error:
            result['dependencies'][name] = type(error).__name__
    return json.dumps(result, ensure_ascii=False)


def dependencies():
    """Exercise the newly built Android native extensions with synthetic bytes."""
    from importlib.metadata import version
    from io import BytesIO
    from cryptography.fernet import Fernet, InvalidToken
    from PIL import Image, features
    from pydantic import BaseModel, ValidationError
    from pypdf import PdfWriter
    import quickjs
    from zoneinfo import ZoneInfo
    from app.material_files import prepare_material_file, render_material_page
    from app.sync_canonical import encode

    result = {'checked_at_ns': time.time_ns(), 'python_abi': sys.implementation._multiarch, 'versions': {name: version(name) for name in ('fastapi','pydantic-core','cryptography','cffi','Pillow','pypdf','pypdfium2','quickjs','rfc8785','uvicorn','websockets','tzdata')}}
    class Sample(BaseModel):
        value: int
    assert Sample(value=42).value == 42
    try:
        Sample(value='invalid')
        raise AssertionError('invalid input was accepted')
    except ValidationError:
        result['pydantic'] = True
    cipher = Fernet(Fernet.generate_key())
    encrypted = cipher.encrypt(b'synthetic local secret')
    assert cipher.decrypt(encrypted) == b'synthetic local secret'
    try:
        cipher.decrypt(encrypted[:-5] + b'xxxxx')
        raise AssertionError('invalid ciphertext was accepted')
    except InvalidToken:
        result['fernet'] = True
    result['images'] = {}
    for format, suffix, media in [('PNG','.png','image/png'),('JPEG','.jpg','image/jpeg'),('WEBP','.webp','image/webp')]:
        buffer = BytesIO()
        Image.new('RGB',(3,2),(100,120,140)).save(buffer,format=format)
        original = buffer.getvalue()
        prepare_material_file('synthetic'+suffix,original)
        rendered, mime = render_material_page(original,media)
        assert mime == 'image/png' and Image.open(BytesIO(rendered)).size == (3,2)
        result['images'][format] = True
    document = PdfWriter();document.add_blank_page(width=72,height=144)
    buffer=BytesIO();document.write(buffer)
    raw=buffer.getvalue();prepare_material_file('synthetic.pdf',raw)
    rendered,mime=render_material_page(raw,'application/pdf')
    assert mime=='image/png' and Image.open(BytesIO(rendered)).size==(144,288)
    result['pdf'] = True
    assert quickjs.Context().eval('6 * 7') == 42
    result['quickjs'] = True
    assert str(ZoneInfo('Asia/Shanghai')) == 'Asia/Shanghai'
    result['timezone'] = True
    assert encode({'v':-0.0,'name':'学海无涯'}) == '{"name":"学海无涯","v":0}'.encode()
    result['canonical'] = True
    return json.dumps(result,ensure_ascii=False)
