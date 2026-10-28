"""Build the existing Rust V3 sidecar for packaging as an Android native binary.

This does not enable synchronization, provision a workspace, or add any peer.
The app host must still validate its schema, settings and explicit authority.
"""
import argparse
import os
from pathlib import Path
import subprocess
import shutil

parser = argparse.ArgumentParser()
parser.add_argument('--abi', choices=('arm64-v8a', 'x86_64'), required=True)
parser.add_argument('--debug', action='store_true')
args = parser.parse_args()
project = Path(__file__).resolve().parent
native = project.parent
target = 'aarch64-linux-android' if args.abi == 'arm64-v8a' else 'x86_64-linux-android'
sdk = Path(os.environ.get('ANDROID_HOME', Path.home() / '.local/share/nautilus-toolchains/android-sdk'))
toolchain = sdk / 'ndk/27.3.13750724/toolchains/llvm/prebuilt/linux-x86_64/bin'
compiler = toolchain / f'{target}26-clang'
env = {**os.environ, f'CARGO_TARGET_{target.upper().replace("-", "_")}_LINKER': str(compiler),
       f'CC_{target.replace("-", "_")}': str(compiler), f'AR_{target.replace("-", "_")}': str(toolchain / 'llvm-ar')}
cargo = shutil.which('cargo') or str(Path.home() / '.cargo/bin/cargo')
subprocess.run([cargo, 'rustc', '-p', 'nautilus-sync-v3', '--bin', 'nautilus-sync-v3',
                '--manifest-path', str(native / 'Cargo.toml'), '--target', target, '--locked',
                *([] if args.debug else ['--release']), '--', '-C', 'link-arg=-Wl,-z,max-page-size=16384'], env=env, check=True)
source = native / 'target' / target / ('debug' if args.debug else 'release') / 'nautilus-sync-v3'
output = project / 'build/sync-libs' / args.abi / 'libnautilus_sync_v3.so'
output.parent.mkdir(parents=True, exist_ok=True)
shutil.copyfile(source, output)
subprocess.run([str(toolchain / 'llvm-strip'), '--strip-unneeded', str(output)], check=True)
output.chmod(0o755)
print(output)
