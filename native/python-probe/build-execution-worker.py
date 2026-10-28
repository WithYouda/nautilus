"""Package a standalone stdlib worker for the independent isolation checks.

Scientific packages and the final business adapter are not enabled by this
stdlib-only build. The business interpreter is not used to execute user code.
"""
from pathlib import Path
import argparse
import hashlib
import io
import json
import os
import subprocess
import tarfile
import zipfile

parser = argparse.ArgumentParser()
parser.add_argument('--abi', choices=('x86_64', 'arm64-v8a'), required=True)
parser.add_argument('--apk', type=Path, required=True)
args = parser.parse_args()
project = Path(__file__).resolve().parent
root = project.parents[1]
work = root/'tmp/nautilus-s5-python-probe'/('execution-'+args.abi)
work.mkdir(parents=True, exist_ok=True)
triple = 'aarch64' if args.abi == 'arm64-v8a' else 'x86_64'
with tarfile.open(Path.home()/f'.cache/cibuildwheel/python-3.13.15-{triple}-linux-android.tar.gz') as source:
    source.extractall(work, members=[item for item in source.getmembers() if item.name.startswith('./prefix/include/')], filter='data')
output = project/'app/build/native-probe/jniLibs'/args.abi
output.mkdir(parents=True, exist_ok=True)
modules = {}
with zipfile.ZipFile(args.apk) as apk, zipfile.ZipFile(output/'libnautilus_execution_data.so', 'w', compression=zipfile.ZIP_STORED) as bundle:
    (work/'libpython3.13.so').write_bytes(apk.read(f'lib/{args.abi}/libpython3.13.so'))
    with zipfile.ZipFile(io.BytesIO(apk.read('assets/chaquopy/stdlib-common.imy'))) as library:
        for name in library.namelist(): bundle.writestr(name, library.read(name))
    native = {}
    with zipfile.ZipFile(io.BytesIO(apk.read(f'assets/chaquopy/stdlib-{args.abi}.imy'))) as library:
        native.update({name:library.read(name) for name in library.namelist() if name.endswith('.so')})
    prefix = f'assets/chaquopy/bootstrap-native/{args.abi}/'
    native.update({name[len(prefix):]:apk.read(name) for name in apk.namelist() if name.startswith(prefix) and name.endswith('.so') and '/' not in name[len(prefix):]})
    for name, content in native.items():
        module = name.split('.cpython-')[0].removesuffix('.so').replace('/', '.')
        filename = 'libnautilus_ext_'+hashlib.sha256(module.encode()).hexdigest()[:24]+'.so'
        (output/filename).write_bytes(content); modules[module] = filename
    bundle.writestr('_nautilus_extensions.py', 'modules = '+repr(modules)+'\n')
    bundle.writestr('_nautilus_runner.py', (project/'app/src/main/python/execution_runner.py').read_bytes())
sdk = Path(os.environ.get('ANDROID_HOME', Path.home()/'.local/share/nautilus-toolchains/android-sdk'))
cc = sdk/f'ndk/27.3.13750724/toolchains/llvm/prebuilt/linux-x86_64/bin/{triple}-linux-android26-clang'
subprocess.run([str(cc), '-fPIE', '-pie', '-O2', '-I'+str(work/'prefix/include/python3.13'), str(project/'app/src/main/c/python_worker.c'), '-L'+str(work), '-lpython3.13', '-Wl,-z,max-page-size=16384', '-o', str(output/'libnautilus_execution_worker.so')], check=True)
print(output/'libnautilus_execution_worker.so')

subprocess.run([str(cc), '-shared', '-fPIC', '-O2', str(project/'app/src/main/c/execution_bridge.c'), '-Wl,-z,max-page-size=16384', '-o', str(output/'libnautilus_execution_bridge.so')], check=True)
