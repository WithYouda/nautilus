"""Compile the isolated CPython startup proof for a selected Android ABI."""
from pathlib import Path
import io
import argparse
import os
import subprocess
import tarfile
import zipfile

parser = argparse.ArgumentParser()
parser.add_argument('--abi', choices=('x86_64', 'arm64-v8a'), default='x86_64')
abi = parser.parse_args().abi
triple = 'aarch64' if abi == 'arm64-v8a' else 'x86_64'
project = Path(__file__).resolve().parent
root = project.parents[1]
work = root / 'tmp/nautilus-s5-python-probe' / ('native-arm64' if abi == 'arm64-v8a' else 'native')
work.mkdir(parents=True, exist_ok=True)
archive = Path.home()/f'.cache/cibuildwheel/python-3.13.15-{triple}-linux-android.tar.gz'
with tarfile.open(archive) as source:
    headers = [item for item in source.getmembers() if item.name.startswith('./prefix/include/')]
    source.extractall(work, members=headers, filter='data')
with zipfile.ZipFile(project/'app/build/outputs/apk/debug/app-debug.apk') as apk:
    (work/'libpython3.13.so').write_bytes(apk.read(f'lib/{abi}/libpython3.13.so'))
    frozen = []
    declarations = []
    with zipfile.ZipFile(io.BytesIO(apk.read('assets/chaquopy/stdlib-common.imy'))) as library:
        for index, name in enumerate(sorted(name for name in library.namelist() if name.endswith('.pyc') and all(part.isidentifier() for part in name[:-4].split('/')))):
            code = library.read(name)[16:]
            symbol = f'probe_frozen_{index}'
            declarations.append('static const unsigned char ' + symbol + '[] = {' + ','.join(str(byte) for byte in code) + '};')
            module = name[:-4].replace('/', '.')
            package = module.endswith('.__init__')
            if package: module = module[:-9]
            frozen.append('{' + f'"{module}", {symbol}, {len(code)}, {int(package)}' + '}')
    (work/'frozen_bootstrap.h').write_text('\n'.join(declarations) + '\nstatic const struct _frozen probe_frozen_modules[] = {' + ','.join(frozen) + ',{NULL,NULL,0,0}};\n')

sdk = Path(os.environ.get('ANDROID_HOME', Path.home()/'.local/share/nautilus-toolchains/android-sdk'))
cc = sdk/f'ndk/27.3.13750724/toolchains/llvm/prebuilt/linux-x86_64/bin/{triple}-linux-android26-clang'
output = project/f'app/build/native-probe/jniLibs/{abi}/libnautilus_python_probe.so'
output.parent.mkdir(parents=True, exist_ok=True)
subprocess.run([str(cc), '-shared', '-fPIC', '-O2', '-I'+str(work), '-I'+str(work/'prefix/include/python3.13'), str(project/'app/src/main/c/isolated_python.c'), '-L'+str(work), '-lpython3.13', '-Wl,-z,max-page-size=16384', '-Wl,-soname,libnautilus_python_probe.so', '-o', str(output)], check=True)
print(output)

# A non-executable packaged resource validates read-only access in the isolated UID.
with zipfile.ZipFile(output.parent/'libnautilus_data.so', 'w', compression=zipfile.ZIP_STORED) as bundle:
    bundle.writestr('check.txt', 'synthetic packaged resource')
