"""Read user-selected learning documents and publish explicitly approved new notes."""
from contextlib import contextmanager
import heapq
import os
from pathlib import Path
import stat
from uuid import uuid4

from .harness_journal import erase_sources
from .harness_model import HarnessToolError
from .learning_domain import DomainError
from .obsidian import _file_flags, _relative_parts


MAX_FILE = 128 * 1024
SUFFIXES = {'.md', '.txt', '.csv'}


def fail(message='工作区路径不可用。'):
    raise HarnessToolError(message)


def allowed_path(relative, *, directory=False, writable=False):
    if directory and relative == '':
        return []
    parts = _relative_parts(relative)
    if any(p.startswith('.') or '\\' in p or any(ord(ch) < 32 for ch in p) for p in parts):
        fail()
    if not directory and Path(parts[-1]).suffix.lower() not in ({'.md', '.txt'} if writable else SUFFIXES):
        fail('请选择学习文本。')
    return parts


def select_workspace(chats, owner, root, allow_proposals):
    service = chats.materials.obsidian
    if not service.valid_saved_root(root):
        fail('请选择系统授予访问的学习目录。')
    saf = root.startswith('content://')
    if saf:
        # The Android picker persists a read-only tree URI for this device.
        allow_proposals = False
    else:
        path = Path(root)
        if (not path.is_absolute() or path == Path('/') or '..' in path.parts
                or any(ord(ch) < 32 for ch in root)):
            fail()
        check_location(chats, path)
    with service.open_vault(root) as vault:
        info = os.fstat(vault.descriptor)
    with chats.materials.db.transaction(immediate=True) as c:
        previous = c.execute('SELECT grant_id FROM learning_tool_workspace WHERE owner_id=?', (owner,)).fetchone()
        if previous:
            erase_sources(c, owner, [('study_workspace', previous[0])], replay_only=True)
        c.execute('DELETE FROM learning_tool_workspace WHERE owner_id=?', (owner,))
        c.execute('INSERT INTO learning_tool_workspace VALUES (?,?,?,?,?,?)',
                  (owner, uuid4().hex, root, str(info.st_dev), str(info.st_ino), allow_proposals))


def check_location(chats, path):
    private = [chats.database.database_path.parent, chats.materials.db.database_path.parent,
               Path('/proc'), Path('/sys'), Path('/dev')]
    for data in list(private[:2]):
        if data.parent.name == 'profiles':
            private.append(data.parent.parent)
    if any(path.is_relative_to(base) for base in private):
        fail('请选择自己的学习文档目录。')


@contextmanager
def directory(chats, grant, parts):
    with chats.materials.obsidian.open_vault(grant['root']) as vault:
        check_location(chats, vault.root.joinpath(*parts))
        info = os.fstat(vault.descriptor)
        if (str(info.st_dev), str(info.st_ino)) != (grant['device'], grant['inode']):
            fail('工作区目录已经变更，请重新选择。')
        opened = []
        current = vault.descriptor
        try:
            for part in parts:
                current = vault._open_child(part, True, current)
                opened.append(current)
            yield vault, current
            if grant['root'].startswith('content://'):
                vault._check()
        finally:
            for child in reversed(opened):
                vault._close_descriptor(child)


def listing(chats, grant, path, after):
    parts = allowed_path(path, directory=True)
    def visible(entries, prefix):
        for entry in entries:
            name = entry.name
            if name <= after or name.startswith('.') or '\\' in name or any(ord(ch) < 32 for ch in name):
                continue
            try:
                check_location(chats, prefix / name)
            except HarnessToolError:
                continue
            if entry.is_dir(follow_symlinks=False):
                yield name, 'directory'
            elif Path(name).suffix.lower() in SUFFIXES and entry.is_file(follow_symlinks=False):
                yield name, 'file'
    with directory(chats, grant, parts) as (vault, fd), os.scandir(fd) as entries:
        page = heapq.nsmallest(61, visible(entries, vault.root.joinpath(*parts)))
    return {'items': [{'name': n, 'kind': k} for n, k in page[:60]],
            'next_after': page[59][0] if len(page) > 60 else None}


def read_bytes(fd):
    with os.fdopen(fd, 'rb', closefd=False) as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > MAX_FILE:
            fail('只能读取工作区内 128 KiB 以内的独立文本文件。')
        data = stream.read(MAX_FILE + 1)
        if len(data) > MAX_FILE or b'\x00' in data:
            fail('文件不是可读取的学习文本。')
        return data


def read_text(chats, grant, path):
    parts = allowed_path(path)
    with directory(chats, grant, parts[:-1]) as (vault, fd):
        child = vault._open_child(parts[-1], False, fd)
        try:
            return read_bytes(child).decode('utf-8-sig')
        finally:
            vault._close_descriptor(child)


def propose(c, chats, owner, grant, path, content):
    parts = allowed_path(path, writable=True)
    with directory(chats, grant, parts[:-1]) as (_, fd):
        try:
            os.stat(parts[-1], dir_fd=fd, follow_symlinks=False)
        except FileNotFoundError:
            pass
        else:
            fail('同名文件已存在，请换一个名称。')
    proposal_id = uuid4().hex
    c.execute('INSERT INTO learning_tool_file_proposal VALUES (?,?,?,?,?)',
              (proposal_id, owner, grant['grant_id'], path, content))
    return {'id': proposal_id, 'path': path, 'status': 'pending_review'}


def approve(chats, owner, identifier):
    with chats.materials.db.transaction(immediate=True) as c:
        item = c.execute('''SELECT p.*,w.root,w.device,w.inode FROM learning_tool_file_proposal p
            JOIN learning_tool_workspace w USING(owner_id,grant_id)
            WHERE p.owner_id=? AND p.id=? AND w.allow_proposals=1''', (owner, identifier)).fetchone()
        if not item:
            raise DomainError('proposal_unavailable', 404)
        parts = allowed_path(item['path'], writable=True)
        data = item['content'].encode('utf-8')
        with directory(chats, item, parts[:-1]) as (_, fd):
            temp = '.nautilus-' + uuid4().hex
            with os.fdopen(os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600, dir_fd=fd), 'wb') as stream:
                try:
                    stream.write(data)
                    stream.flush()
                    os.fsync(stream.fileno())
                    try:
                        os.link(temp, parts[-1], src_dir_fd=fd, dst_dir_fd=fd, follow_symlinks=False)
                        status = 'created'
                    except FileExistsError:
                        existing = os.open(parts[-1], _file_flags(), dir_fd=fd)
                        try:
                            matches = read_bytes(existing) == data
                        finally:
                            os.close(existing)
                        if not matches:
                            fail('同名文件已存在，无法写入。')
                        status = 'already_present'
                finally:
                    os.unlink(temp, dir_fd=fd)
            os.fsync(fd)
        c.execute('DELETE FROM learning_tool_file_proposal WHERE id=? AND owner_id=?', (identifier, owner))
    return {'path': item['path'], 'status': status}
