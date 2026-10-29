"""Package explicitly supplied musl scientific wheels for a fixed Android check.

No downloads or business interpreter changes. Library relocation and the one
Matplotlib resource-path adaptation are specific to this read-only APK layout.
This is not the final executor, filesystem implementation or product manifest.
"""
import argparse
import hashlib
import json
import os
import struct
import subprocess
import zipfile
from pathlib import Path

parser = argparse.ArgumentParser()
parser.add_argument('--abi', choices=('x86_64','arm64-v8a'), required=True)
parser.add_argument('--python', type=Path, required=True)
parser.add_argument('--musl', type=Path, required=True)
parser.add_argument('--science', type=Path, required=True)
parser.add_argument('--zlib', type=Path, required=True)
parser.add_argument('--patchelf', type=Path, required=True)
parser.add_argument('--font-cache', type=Path, required=True)
args = parser.parse_args()
project = Path(__file__).resolve().parent
output = project/'app/build/native-probe/jniLibs'/args.abi
output.mkdir(parents=True, exist_ok=True)
machine = 62 if args.abi == 'x86_64' else 183

def elf(source):
    raw = source.read_bytes()
    if raw[:4] != b'\x7fELF' or struct.unpack_from('<H', raw, 18)[0] != machine:
        raise SystemExit('Scientific input ABI mismatch: ' + source.name)
    return raw

files = [p for p in args.science.rglob('*') if p.is_file() and '.so' in p.name]
files.append(args.zlib/'lib/libz.so.1.3.2')
renames, contents, modules = {}, {}, {}
for path in files:
    raw = elf(path)
    name = 'libnautilus_musl_dep_' + hashlib.sha256(raw).hexdigest()[:24] + '.so'
    previous = renames.setdefault(path.name, name)
    if previous != name: raise SystemExit('Conflicting library names: ' + path.name)
    contents[name] = raw
    if '.cpython-' in path.name:
        modules[str(path.relative_to(args.science)).split('.cpython-')[0].replace('/', '.')] = name
renames['libz.so.1'] = renames['libz.so.1.3.2']
renames['libc.so'] = renames['libc.musl-' + ('x86_64' if machine == 62 else 'aarch64') + '.so.1'] = 'libnautilus_musl.so'
for source, name in ((args.musl/'lib/libc.so','libnautilus_musl.so'),
                     (args.python/'bin/python3.12','libnautilus_musl_python.so')):
    contents[name] = elf(source)
for name, raw in contents.items():
    path = output/name; path.write_bytes(raw)
    if name == 'libnautilus_musl.so': continue
    needed = subprocess.check_output([str(args.patchelf),'--print-needed',str(path)],text=True).splitlines()
    command = [str(args.patchelf),'--set-rpath','$ORIGIN']
    for dependency in needed:
        if dependency not in renames: raise SystemExit('Unpackaged dependency: ' + dependency)
        command += ['--replace-needed',dependency,renames[dependency]]
    command += [str(path)]
    subprocess.run(command,check=True)

fonts = {}
data_root = args.science/'matplotlib/mpl-data'
for path in sorted((data_root/'fonts').rglob('*')):
    if path.is_file():
        raw=path.read_bytes(); name='libnautilus_font_'+hashlib.sha256(raw).hexdigest()[:24]+'.so'
        (output/name).write_bytes(raw)
        fonts[str(path.relative_to(data_root))] = name

with zipfile.ZipFile(output/'libnautilus_musl_data.so','w',compression=zipfile.ZIP_STORED) as bundle:
    # zipimport needs the directory entry for this namespace package, which
    # deliberately has no __init__.py. Otherwise mplot3d cannot be imported.
    bundle.writestr('mpl_toolkits/', b'')
    for root in (args.python/'lib/python3.12',args.science):
        for path in sorted(root.rglob('*')):
            relative=path.relative_to(root)
            if not path.is_file() or set(relative.parts).intersection({'__pycache__','site-packages','lib-dynload'}) or '.so' in path.name:
                continue
            raw=path.read_bytes()
            if root == args.science and str(relative) == 'matplotlib/__init__.py':
                source=raw.decode(); original='return str(Path(__file__).with_name("mpl-data"))'
                if source.count(original)!=1: raise SystemExit('Unexpected Matplotlib data-path implementation')
                raw=source.replace(original,'return sys._nautilus_mpl_data').encode()
            bundle.writestr(str(relative),raw)
    bundle.writestr('_nautilus_native_modules.json',json.dumps(modules))
    bundle.writestr('_nautilus_fonts.json',json.dumps(fonts))
    bundle.writestr('_nautilus_font_cache.json',args.font_cache.read_bytes())
    bundle.writestr('_nautilus_musl_science_probe.py',(project/'app/src/main/python/musl_science_probe.py').read_bytes())
sdk=Path(os.environ.get('ANDROID_HOME',Path.home()/'.local/share/nautilus-toolchains/android-sdk'))
diagnostic=output/'libnautilus_musl_diagnostics.so'
subprocess.run([str(args.musl/'bin/musl-gcc'),'-shared','-fPIC','-O2','-Wl,-z,max-page-size=16384',
                str(project/'app/src/main/c/musl_probe_diagnostics.c'),'-o',str(diagnostic)],check=True)
subprocess.run([str(args.patchelf),'--set-rpath','$ORIGIN','--replace-needed','libc.so','libnautilus_musl.so',str(diagnostic)],check=True)
triple='x86_64' if machine==62 else 'aarch64'
cc=sdk/f'ndk/27.3.13750724/toolchains/llvm/prebuilt/linux-x86_64/bin/{triple}-linux-android26-clang'
subprocess.run([str(cc),'-shared','-fPIC','-O2',str(project/'app/src/main/c/execution_bridge.c'),
                '-Wl,-z,max-page-size=16384','-o',str(output/'libnautilus_execution_bridge.so')],check=True)
print(json.dumps({'native_modules':len(modules),'shared_libraries':len(contents),'font_files':len(fonts)}))
