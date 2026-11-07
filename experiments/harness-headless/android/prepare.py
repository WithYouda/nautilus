"""Prepare only the isolated H1 probe; never reads Nautilus app data or keys."""
import argparse
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import urllib.request
import zipfile

project = Path(__file__).resolve().parent
repo = project.parents[2]
parser = argparse.ArgumentParser()
parser.add_argument('--abi', choices=('arm64-v8a', 'x86_64'), default='x86_64')
args = parser.parse_args()
cache = repo / 'tmp/harness-research-20261107/node-mobile'
archive = cache / 'nodejs-mobile-android-24.22.1-0.zip'
expected = 'd6fd9f610fe5d81fede8f0d400c5a62723247725a19831835f15abf4f0604250'
url = 'https://github.com/fogtape/nodejs-mobile/releases/download/v24.22.1-0/' + archive.name
cache.mkdir(parents=True, exist_ok=True)
if not archive.exists():
    staging = archive.with_suffix('.downloading')
    with urllib.request.urlopen(url, timeout=30) as response, staging.open('wb') as output:
        shutil.copyfileobj(response, output)
    with staging.open('rb') as stream:
        if hashlib.file_digest(stream, 'sha256').hexdigest() != expected:
            raise RuntimeError('Node Mobile release checksum mismatch')
    staging.replace(archive)
with archive.open('rb') as stream:
    if hashlib.file_digest(stream, 'sha256').hexdigest() != expected:
        raise RuntimeError('Cached Node Mobile release checksum mismatch')
runtime = cache / 'runtime'
with zipfile.ZipFile(archive) as package:
    for entry in package.infolist():
        path = Path(entry.filename)
        if path.is_absolute() or '..' in path.parts:
            raise RuntimeError('Unsafe release archive path')
        if entry.filename.startswith(('include/', f'bin/{args.abi}/')):
            package.extract(entry, runtime)

sdk = Path(os.environ.get('ANDROID_HOME', Path.home() / '.local/share/nautilus-toolchains/android-sdk'))
toolchain = sdk / 'ndk/27.3.13750724/toolchains/llvm/prebuilt/linux-x86_64'
target = 'x86_64-linux-android' if args.abi == 'x86_64' else 'aarch64-linux-android'
libs = project / 'build/probe-libs' / args.abi
assets = project / 'build/probe-assets'
libs.mkdir(parents=True, exist_ok=True)
assets.mkdir(parents=True, exist_ok=True)
shutil.copyfile(runtime / 'bin' / args.abi / 'libnode.so', libs / 'libnode.so')
shutil.copyfile(toolchain / 'sysroot/usr/lib' / target / 'libc++_shared.so', libs / 'libc++_shared.so')
subprocess.run([
    str(toolchain / 'bin' / f'{target}26-clang++'), '-std=c++20', '-shared', '-fPIC', '-O2',
    '-I' + str(runtime / 'include/node'), str(project / 'src/main/cpp/host.cpp'),
    '-L' + str(libs), '-lnode', '-Wl,-z,max-page-size=16384',
    '-Wl,-soname,libharness_probe.so', '-o', str(libs / 'libharness_probe.so'),
], check=True)
subprocess.run([
    str(toolchain / 'bin' / f'{target}26-clang++'), '-std=c++20', '-fPIE', '-pie', '-O2',
    '-I' + str(runtime / 'include/node'), str(project / 'src/main/cpp/runner.cpp'),
    '-L' + str(libs), '-lnode', '-Wl,-rpath,$ORIGIN', '-Wl,-z,max-page-size=16384',
    '-o', str(libs / 'libharness_runner.so'),
], check=True)
modules = project.parent / 'node_modules'
if not (modules / '@deepseek-ai/dsh-agent-loop/package.json').is_file():
    raise RuntimeError('Run npm ci in the headless experiment before preparing Android')
# Upstream reads package.json relative to import.meta.url, so preserve package paths.
# Do not replace that original runtime behavior with a bundler shim.
with zipfile.ZipFile(assets / 'headless.zip', 'w', zipfile.ZIP_DEFLATED) as code:
    code.write(project.parent / 'smoke.mjs', 'smoke.mjs')
    code.write(project.parent / 'bridge.mjs', 'bridge.mjs')
    for path in sorted(modules.rglob('*')):
        if path.is_file() and not path.is_symlink():
            code.write(path, path.relative_to(project.parent).as_posix())
print(f'Prepared {args.abi}; runtime SHA-256 {expected}')
