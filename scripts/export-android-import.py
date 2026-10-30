#!/usr/bin/env python3
"""Preview first; export a stopped legacy workspace only with its exact digest."""
import argparse
import json
import os
from pathlib import Path
import shutil
import zipfile
from uuid import uuid4

from app.credentials import CredentialStore
from app.sync_restore import _path
from app.initial_import_snapshot import (preview_initial_import_snapshot, create_initial_import_snapshot,
                                         inspect_initial_import_snapshot)
from app.purge_storage import storage_lock, unregister_missing_backup


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--data-dir', required=True, type=Path)
    parser.add_argument('--output', type=Path)
    parser.add_argument('--confirmed-digest')
    args = parser.parse_args()
    root = _path(args.data_dir)
    main_db, learning_db = root / 'nautilus.sqlite3', root / 'learning.sqlite3'
    credentials = CredentialStore(root / 'runtime' / 'credentials')
    if not args.output:
        print(json.dumps(preview_initial_import_snapshot(main_db, learning_db, credentials=credentials), ensure_ascii=False, indent=2))
        return
    if not args.confirmed_digest:
        parser.error('Export requires the exact reviewed --confirmed-digest; omit --output to preview.')
    output = args.output.expanduser().resolve()
    if output.exists(): parser.error('Output already exists.')
    snapshot = output.parent / ('.initial-import-' + uuid4().hex)
    created_output = False
    try:
        create_initial_import_snapshot(main_db, learning_db, snapshot, credentials=credentials, confirmed_digest=args.confirmed_digest)
        with output.open('xb') as raw:
            created_output = True; os.fchmod(raw.fileno(), 0o600)
            with zipfile.ZipFile(raw, 'w', compression=zipfile.ZIP_DEFLATED) as bundle:
                for path in sorted(snapshot.rglob('*')):
                    if path.is_file(): bundle.write(path, path.relative_to(snapshot).as_posix())
            raw.flush(); os.fsync(raw.fileno())
        inspect_initial_import_snapshot(snapshot)
        if preview_initial_import_snapshot(main_db, learning_db, credentials=credentials)['digest'] != args.confirmed_digest:
            raise RuntimeError('Source changed; preview and confirm again.')
        print(json.dumps({'file': str(output), 'bytes': output.stat().st_size, 'credentials_included': False}, ensure_ascii=False))
    except BaseException:
        if created_output: output.unlink(missing_ok=True)
        raise
    finally:
        if snapshot.exists(): shutil.rmtree(snapshot)
        for source in (main_db, learning_db):
            if source.is_file():
                with storage_lock(source): unregister_missing_backup(source, snapshot / source.name)


if __name__ == '__main__':
    main()
