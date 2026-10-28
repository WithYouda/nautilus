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
