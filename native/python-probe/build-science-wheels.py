"""Build the existing scientific-package versions for an Android check ABI.

Run with the local cibuildwheel tools environment. Source archives must already
be downloaded and checked; this helper never substitutes desktop wheels. Runtime
imports, figures and execution limits still need separate device verification.
"""
import argparse
import os
from pathlib import Path
import subprocess
import sys

parser = argparse.ArgumentParser()
parser.add_argument('--abi', choices=('x86_64', 'arm64-v8a'), required=True)
args = parser.parse_args()
project = Path(__file__).resolve().parent
work = project.parents[1] / 'tmp/nautilus-s5-python-probe'
sdk = Path(os.environ.get('ANDROID_HOME', Path.home() / '.local/share/nautilus-toolchains/android-sdk'))
toolchain = sdk / 'ndk/27.3.13750724/toolchains/llvm/prebuilt/linux-x86_64/bin'
arch = 'aarch64' if args.abi == 'arm64-v8a' else 'x86_64'
tag = args.abi.replace('-', '_')
cross = work / f'science-{arch}.ini'
cross.write_text(f'''[binaries]
c = '{toolchain}/{arch}-linux-android24-clang'
cpp = '{toolchain}/{arch}-linux-android24-clang++'
ar = '{toolchain}/llvm-ar'
strip = '{toolchain}/llvm-strip'
[host_machine]
system = 'android'
cpu_family = '{arch}'
cpu = '{arch}'
endian = 'little'
[properties]
needs_exe_wrapper = true
longdouble_format = 'IEEE_QUAD_LE'
''')
config = work / 'science-build.toml'
config.write_text('[tool.cibuildwheel]\n')
constraints = work / 'science-numpy-constraint.txt'
constraints.write_text('numpy==2.2.6\n')
wheels = work / 'wheels'
package_cache = work / 'science-package-cache'
package_cache.mkdir(exist_ok=True)
env = {**os.environ, 'CIBW_ARCHS': tag, 'CIBW_BUILD': f'cp313-android_{tag}', 'CIBW_TEST_SKIP': '*',
       'CIBW_BEFORE_ALL': 'true', 'CIBW_BEFORE_BUILD': 'true',
       'CIBW_ENVIRONMENT': f'PIP_CONSTRAINT={constraints} UV_CONSTRAINT={constraints} PIP_FIND_LINKS={wheels} UV_FIND_LINKS={wheels} MESON_PACKAGE_CACHE_DIR={package_cache}'}
for name, version in [('numpy', '2.2.6'), ('matplotlib', '3.10.1'), ('pandas', '2.2.3')]:
    if list(wheels.glob(f'{name}-{version}-cp313-*-android_*_{tag}.whl')):
        print(f'Reusing {name} {version} {args.abi}', flush=True)
        continue
    source = work / 'sources' / f'{name}-{version}.tar.gz'
    if not source.is_file():
        raise FileNotFoundError(source)
    settings = f'setup-args=--cross-file={cross}'
    if name == 'numpy':
        settings += ' setup-args=-Dblas=none setup-args=-Dlapack=none setup-args=-Dcpu-dispatch=none'
    env['CIBW_CONFIG_SETTINGS'] = settings
    subprocess.run([sys.executable, str(project / 'build-wheel.py'), '--platform', 'android',
                    '--config-file', str(config), '--output-dir', str(wheels), str(source)], env=env, check=True)
