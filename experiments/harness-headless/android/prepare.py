"""Build the installed Node runner and the pinned core for the app or H1 probe."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import urllib.request
import zipfile


project = Path(__file__).resolve().parent
repo = project.parents[2]
core = project.parent
parser = argparse.ArgumentParser()
parser.add_argument('--abi', choices=('arm64-v8a', 'x86_64'), action='append')
parser.add_argument('--app', action='store_true', help='Prepare the application runtime')
args = parser.parse_args()
abis = args.abi or ['x86_64']
cache = repo / 'tmp/harness-research-20261107/node-mobile'
cache.mkdir(parents=True, exist_ok=True)
release = 'v24.22.1-0'
source = 'b5bcc8d8e70f055333cd5efc317e3eb55bf0c9a5'
recipe = 'd4aedf536d035bf4eeab7a7a6e18b73d154d0ea5'
archive_name = 'nodejs-mobile-android-24.22.1-0.zip'
release_hash = 'd6fd9f610fe5d81fede8f0d400c5a62723247725a19831835f15abf4f0604250'
app_build = repo / 'native/android-runtime/build'


def pinned_file(path, url, expected):
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.is_file():
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as temp:
            staging = Path(temp.name)
        try:
            with urllib.request.urlopen(url, timeout=60) as response, staging.open('wb') as output:
                shutil.copyfileobj(response, output)
            with staging.open('rb') as stream:
                if hashlib.file_digest(stream, 'sha256').hexdigest() != expected:
                    raise RuntimeError(f'Download checksum mismatch for {path.name}')
            staging.replace(path)
        finally:
            staging.unlink(missing_ok=True)
    with path.open('rb') as stream:
        if hashlib.file_digest(stream, 'sha256').hexdigest() != expected:
            raise RuntimeError(f'Cached checksum mismatch for {path.name}')
    return path


archive = pinned_file(cache / archive_name,
    f'https://github.com/fogtape/nodejs-mobile/releases/download/{release}/{archive_name}', release_hash)
runtime = cache / 'runtime'
with zipfile.ZipFile(archive) as package:
    for entry in package.infolist():
        path = Path(entry.filename)
        if path.is_absolute() or '..' in path.parts:
            raise RuntimeError('Unsafe release archive path')
        if entry.filename.startswith(('include/', *(f'bin/{abi}/' for abi in abis))):
            package.extract(entry, runtime)

sdk = Path(os.environ.get('ANDROID_HOME', Path.home() / '.local/share/nautilus-toolchains/android-sdk'))
toolchain = sdk / 'ndk/27.3.13750724/toolchains/llvm/prebuilt/linux-x86_64'
for abi in abis:
    target = 'x86_64-linux-android' if abi == 'x86_64' else 'aarch64-linux-android'
    libs = (app_build / 'harness-libs' if args.app else project / 'build/probe-libs') / abi
    libs.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(runtime / 'bin' / abi / 'libnode.so', libs / 'libnode.so')
    shutil.copyfile(toolchain / 'sysroot/usr/lib' / target / 'libc++_shared.so', libs / 'libc++_shared.so')
    compiler = [str(toolchain / 'bin' / f'{target}26-clang++'), '-std=c++20', '-O2',
                '-I' + str(runtime / 'include/node'), '-L' + str(libs), '-Wl,-z,max-page-size=16384']
    if not args.app:
        subprocess.run([*compiler, '-shared', '-fPIC', project / 'src/main/cpp/host.cpp', '-lnode',
                        '-Wl,-soname,libharness_probe.so', '-o', libs / 'libharness_probe.so'], check=True)
    subprocess.run([*compiler, '-fPIE', '-pie', project / 'src/main/cpp/runner.cpp',
                    '-lnode', '-Wl,--no-as-needed', '-lc++_shared', '-Wl,--as-needed', '-Wl,-rpath,$ORIGIN',
                    '-o', libs / 'libharness_runner.so'], check=True)

# Preserve package paths/import.meta.url and npm-shipped licenses. Restrict the
# payload to the production dependency closure from the lockfile.
lockfile = core / 'package-lock.json'
dependency_root = core
if args.app:
    # Install from npm's integrity-checked lock in a dedicated directory. The
    # Android payload must not include experiments edited in the live checkout.
    installation = tempfile.TemporaryDirectory(dir=cache)
    dependency_root = Path(installation.name)
    shutil.copyfile(core / 'package.json', dependency_root / 'package.json')
    shutil.copyfile(lockfile, dependency_root / 'package-lock.json')
    subprocess.run(['npm', 'ci', '--ignore-scripts', '--prefer-offline', '--omit=dev',
                    '--no-audit', '--no-fund'], cwd=dependency_root, check=True)
lock = json.loads(lockfile.read_text())['packages']
files = {name: core / name for name in ['bridge.mjs', 'persistence.mjs']}
for name, version in lock.items():
    if not name:
        continue
    folder = dependency_root / name
    if not (folder / 'package.json').is_file() or json.loads((folder / 'package.json').read_text())['version'] != version['version']:
        raise RuntimeError('Install the pinned dependencies with npm ci in experiments/harness-headless')
    for path in folder.rglob('*'):
        if path.is_file() and not path.is_symlink() and 'node_modules' not in path.relative_to(folder).parts:
            files[path.relative_to(dependency_root).as_posix()] = path
if args.app:
    dest = app_build / 'harness-code'
    if dest.exists():
        shutil.rmtree(dest)
    dest.mkdir(parents=True, exist_ok=True)
    # Bundle bridge.mjs + pinned production closure into a single ESM file so
    # Android cold-starts libharness_runner.so without walking 400+ node_modules files.
    shutil.copyfile(core / 'bridge.mjs', dependency_root / 'bridge.mjs')
    shutil.copyfile(core / 'persistence.mjs', dependency_root / 'persistence.mjs')
    dsh_pkg = json.loads((dependency_root / 'node_modules/@deepseek-ai/dsh-llm/package.json').read_text())
    dsh_ver = dsh_pkg['version']
    esbuild_mjs = repo / 'frontend/node_modules/esbuild/lib/main.js'
    bundle_script = (
        f"import * as esbuild from {json.dumps(str(esbuild_mjs))};\n"
        f"import fs from 'node:fs';\n"
        f"await esbuild.build({{\n"
        f"  entryPoints: [{json.dumps(str(dependency_root / 'bridge.mjs'))}],\n"
        f"  outfile: {json.dumps(str(dest / 'bridge.mjs'))},\n"
        f"  bundle: true, platform: 'node', format: 'esm', target: 'node24', minify: true,\n"
        f"  banner: {{ js: \"import {{ createRequire as __nautilusCreateRequire }} from 'node:module'; const require = __nautilusCreateRequire(import.meta.url);\" }},\n"
        f"  plugins: [{{\n"
        f"    name: 'inline-dsh-llm-version',\n"
        f"    setup(build) {{\n"
        f"      build.onLoad({{ filter: /@deepseek-ai[/\\\\]dsh-llm[/\\\\]lib[/\\\\](index|types[/\\\\]attribution)\\.js$/ }}, async (a) => {{\n"
        f"        let contents = await fs.promises.readFile(a.path, 'utf8');\n"
        f"        contents = contents.replace(/createRequire\\(import\\.meta\\.url\\)\\(['\"]\\.\\.\\/package\\.json['\"]\\)/g, '({{ version: {json.dumps(dsh_ver)} }})');\n"
        f"        return {{ contents, loader: 'js' }};\n"
        f"      }});\n"
        f"    }},\n"
        f"  }}],\n"
        f"}});\n"
    )
    subprocess.run(['node', '--input-type=module', '-e', bundle_script], check=True)
    notices = app_build / 'harness-notices'
    if notices.exists():
        shutil.rmtree(notices)
    notices.mkdir(parents=True, exist_ok=True)
    for rel, path in files.items():
        if rel.startswith('node_modules/') and path.name.upper().startswith(('LICENSE', 'NOTICE')):
            target_notice = notices / rel
            target_notice.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(path, target_notice)
    for filename, commit, original, sha in (
        ('node-LICENSE', source, 'LICENSE', 'c373dabed995013e091b1908996a69a1647ef19d400e6c1fd4b7fb06d8bc0f66'),
        ('mobile-LICENSE', recipe, 'LICENSE', '66233b87054d6bca9b0c2f23b027bb2caf1ebd961a6f981616d098dade33af34'),
        ('mobile-NOTICE.md', recipe, 'NOTICE.md', '8d4d85eeb410ddd9017344e11447ce30639961f4848a58df75e7aee8fa55133c'),
    ):
        path = pinned_file(cache / 'notices' / filename,
            f'https://raw.githubusercontent.com/fogtape/nodejs-mobile/{commit}/{original}', sha)
        shutil.copyfile(path, notices / filename)
    shutil.copyfile(toolchain / 'NOTICE', notices / 'NDK-LLVM-NOTICE.txt')
    shutil.copyfile(core / 'DeepSeek-LICENSE', notices / 'DeepSeek-LICENSE')
else:
    files['smoke.mjs'] = core / 'smoke.mjs'
    assets = project / 'build/probe-assets'
    assets.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(assets / 'headless.zip', 'w', zipfile.ZIP_DEFLATED) as code:
        for name, path in sorted(files.items()):
            code.write(path, name)
print(f'Prepared {abis} with Node Mobile {release}, SHA-256 {release_hash}')
