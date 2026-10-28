"""Package a fixed-input musl feasibility probe, not the product code executor.

Inputs are explicitly supplied, previously verified Python Standalone and musl
build directories. The probe keeps the address-space hard limit before exec.
The existing Android business interpreter and original worker remain separate.
"""
import argparse
import os
import shutil
import struct
import subprocess
import zipfile
from pathlib import Path

parser = argparse.ArgumentParser()
parser.add_argument('--abi', choices=('x86_64', 'arm64-v8a'), required=True)
parser.add_argument('--python', type=Path, required=True)
parser.add_argument('--musl', type=Path, required=True)
args = parser.parse_args()
project = Path(__file__).resolve().parent
output = project / 'app/build/native-probe/jniLibs' / args.abi
output.mkdir(parents=True, exist_ok=True)
for source, name in ((args.python / 'bin/python3.13', 'libnautilus_musl_python.so'),
                     (args.musl / 'lib/libc.so', 'libnautilus_musl.so')):
    raw = source.read_bytes()
    if raw[:4] != b'\x7fELF' or struct.unpack_from('<H', raw, 18)[0] != (62 if args.abi == 'x86_64' else 183):
        raise SystemExit('Probe input ABI mismatch')
    shutil.copyfile(source, output / name)
with zipfile.ZipFile(output / 'libnautilus_musl_data.so', 'w', compression=zipfile.ZIP_STORED) as bundle:
    library = args.python / 'lib/python3.13'
    for path in sorted(library.rglob('*')):
        relative = path.relative_to(library)
        if path.is_file() and not set(relative.parts).intersection({'__pycache__', 'site-packages', 'lib-dynload'}):
            bundle.write(path, str(relative))
sdk = Path(os.environ.get('ANDROID_HOME', Path.home() / '.local/share/nautilus-toolchains/android-sdk'))
triple = 'x86_64' if args.abi == 'x86_64' else 'aarch64'
cc = sdk / f'ndk/27.3.13750724/toolchains/llvm/prebuilt/linux-x86_64/bin/{triple}-linux-android26-clang'
subprocess.run([str(cc), '-shared', '-fPIC', '-O2', str(project / 'app/src/main/c/execution_bridge.c'),
                '-Wl,-z,max-page-size=16384', '-o', str(output / 'libnautilus_execution_bridge.so')], check=True)
print(output)
