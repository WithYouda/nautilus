"""Build JPEG, WebP and libffi for the check APK's selected ABI.

Expects the pinned upstream source trees under tmp/nautilus-s5-python-probe/sources.
No downloads, app data, or credentials are handled here.
"""
from pathlib import Path
import argparse
import os
import subprocess

parser = argparse.ArgumentParser()
parser.add_argument('--abi', choices=('x86_64', 'arm64-v8a'), required=True)
abi = parser.parse_args().abi
triple = 'aarch64' if abi == 'arm64-v8a' else 'x86_64'
root = Path(__file__).resolve().parents[2]
work = root/'tmp/nautilus-s5-python-probe'
sources = work/'sources'
sdk = Path(os.environ.get('ANDROID_HOME', Path.home()/'.local/share/nautilus-toolchains/android-sdk'))
ndk = sdk/'ndk/27.3.13750724'
llvm = ndk/'toolchains/llvm/prebuilt/linux-x86_64'
deps = work/('arm64-deps' if abi == 'arm64-v8a' else 'image-deps')
cmake_flags = ['-DCMAKE_TOOLCHAIN_FILE='+str(ndk/'build/cmake/android.toolchain.cmake'), '-DANDROID_ABI='+abi, '-DANDROID_PLATFORM=android-24', '-DCMAKE_BUILD_TYPE=Release', '-DCMAKE_INSTALL_PREFIX='+str(deps), '-DCMAKE_POSITION_INDEPENDENT_CODE=ON']


def run(args, cwd=root, extra=None):
    subprocess.run([str(arg) for arg in args], cwd=cwd, env=os.environ | (extra or {}), check=True)


for name, flags in [
    ('libjpeg-turbo-3.2.0', ['-DENABLE_SHARED=OFF', '-DENABLE_STATIC=ON', '-DWITH_TURBOJPEG=OFF', '-DWITH_SIMD=OFF', '-DWITH_TOOLS=OFF', '-DWITH_TESTS=OFF']),
    ('libwebp-1.6.0', ['-DBUILD_SHARED_LIBS=ON', '-DWEBP_BUILD_ANIM_UTILS=OFF', '-DWEBP_BUILD_CWEBP=OFF', '-DWEBP_BUILD_DWEBP=OFF', '-DWEBP_BUILD_EXTRAS=OFF', '-DWEBP_BUILD_GIF2WEBP=OFF', '-DWEBP_BUILD_IMG2WEBP=OFF', '-DWEBP_BUILD_VWEBP=OFF', '-DWEBP_BUILD_WEBPINFO=OFF', '-DWEBP_BUILD_WEBPMUX=OFF']),
]:
    build = work/(name+'-'+abi+'-build')
    run(['cmake', '-S', sources/name, '-B', build, *cmake_flags, *flags])
    run(['cmake', '--build', build, '-j', '4'])
    run(['cmake', '--install', build])

build = work/('libffi-'+abi+'-build')
build.mkdir(exist_ok=True)
run([sources/'libffi-3.8.0/configure', '--host='+triple+'-linux-android', '--prefix='+str(deps), '--disable-shared', '--enable-static', '--disable-docs'], cwd=build, extra={'CC': str(llvm/f'bin/{triple}-linux-android24-clang'), 'AR': str(llvm/'bin/llvm-ar'), 'RANLIB': str(llvm/'bin/llvm-ranlib'), 'CFLAGS': '-fPIC'})
run(['make', '-j4'], cwd=build)
run(['make', 'install'], cwd=build)
print(deps)
