"""Local Android SAF access; business selection, snapshots and purge stay in ObsidianService."""
import errno
import os
import stat
from pathlib import Path
from urllib.parse import quote, unquote, urlsplit

from app.learning_domain import DomainError
from app.obsidian import ObsidianService, Vault, _relative_parts


def valid_tree(value):
    if not isinstance(value, str) or len(value) > 4096:
        return False
    try:
        uri = urlsplit(value)
    except ValueError:
        return False
    if (uri.scheme != 'content' or uri.netloc != 'com.android.externalstorage.documents'
            or uri.query or uri.fragment or not uri.path.startswith('/tree/')):
        return False
    document = unquote(uri.path[6:])
    volume, separator, path = document.partition(':')
    return bool(separator and volume and '/' not in volume and '\x00' not in document
                and (not path or all(part not in ('', '.', '..') for part in path.split('/')))
                and uri.path == '/tree/' + quote(document, safe="!~'()*"))


class AndroidVault(Vault):
    def __init__(self, tree, platform, guard=None):
        self.tree = tree
        self.platform = platform
        self._paths = {}
        self._devices = None
        if not valid_tree(tree):
            raise DomainError('obsidian_path_invalid', 422)
        if guard is not None:
            guard()
        try:
            expected = str(platform.expectedPath(tree))
            descriptor = int(platform.open(tree, ''))
        except Exception:
            raise DomainError('obsidian_vault_unavailable', 503) from None
        super().__init__(Path(expected), descriptor)
        self._paths[descriptor] = ''
        try:
            self._validate_descriptor(descriptor, '', True)
            self._check(guard)
        except OSError:
            self.close()
            raise DomainError('obsidian_vault_unavailable', 503) from None
        except BaseException:
            self.close()
            raise

    def _validate_descriptor(self, descriptor, relative, directory):
        expected = str(self.root / relative) if relative else str(self.root)
        # The kernel reports the opened object's resolved path. A symlink (even
        # within the vault), renamed root, or different provider backing is refused.
        actual = os.readlink(f'/proc/self/fd/{descriptor}')
        info = os.fstat(descriptor)
        if (actual != expected or not (stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode))):
            raise OSError(errno.ELOOP, 'unsafe_vault_object')
        current = os.lstat(expected)
        # Android exposes per-process FUSE mounts: the provider's FD and this
        # application's path can have different st_dev values for the same
        # inode. Anchor both views at the validated root, then require the same
        # pair for every descendant; never discard either device identity.
        devices = (info.st_dev, current.st_dev)
        if self._devices is None and descriptor == self.descriptor:
            self._devices = devices
        if (devices != self._devices or current.st_ino != info.st_ino
                or not (stat.S_ISDIR(current.st_mode) if directory else stat.S_ISREG(current.st_mode))):
            raise OSError(errno.ESTALE, 'vault_object_changed')

    def _check(self, guard=None):
        if guard is not None:
            guard()
        try:
            if not self.platform.permitted(self.tree):
                raise DomainError('obsidian_vault_unavailable', 503)
            self._validate_descriptor(self.descriptor, '', True)
        except DomainError:
            raise
        except Exception:
            raise DomainError('obsidian_vault_unavailable', 503) from None

    def _open_child(self, name, directory, parent):
        relative = '/'.join(filter(None, (self._paths[parent], name)))
        _relative_parts(relative)
        self._check()
        self._validate_descriptor(parent, self._paths[parent], True)
        current = os.lstat(self.root / relative)  # missing is distinct from a lost grant
        if not (stat.S_ISDIR(current.st_mode) if directory else stat.S_ISREG(current.st_mode)):
            raise OSError(errno.ELOOP, 'unsafe_vault_object')
        try:
            descriptor = int(self.platform.open(self.tree, relative))
        except Exception:
            # SAF exceptions must not leak source paths or provider messages.
            raise OSError(errno.EACCES, 'vault_object_unavailable') from None
        try:
            self._validate_descriptor(descriptor, relative, directory)
            self._validate_descriptor(parent, self._paths[parent], True)
            self._check()
            self._paths[descriptor] = relative
            return descriptor
        except BaseException:
            os.close(descriptor)
            raise

    def _close_descriptor(self, descriptor):
        self._paths.pop(descriptor, None)
        os.close(descriptor)

    def notes(self, failures, guard=None):
        return super().notes(failures, lambda: self._check(guard))

    def read(self, relative_path, guard=None):
        result = super().read(relative_path, lambda: self._check(guard))
        self._check(guard)
        return result


class AndroidObsidianService(ObsidianService):
    def __init__(self, credentials, materials, platform=None):
        super().__init__(credentials, materials)
        if platform is None:
            from java import jclass
            platform = jclass('com.nautilus.pythonprobe.LocalRuntimeService').vaultPlatform()
        self.platform = platform

    def valid_saved_root(self, value):
        return valid_tree(value)

    def prepare_root(self, value):
        with self.open_vault(value) as vault:
            return value, vault.root.name or 'Vault'

    def open_vault(self, root_path, guard=None):
        return AndroidVault(root_path, self.platform, guard)
