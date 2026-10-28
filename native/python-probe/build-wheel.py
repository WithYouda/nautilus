"""Local Android wheel launcher for cibuildwheel 4.3.4.

Pass cibuildwheel's normal arguments. NAUTILUS_BUILD_PYTHON optionally reuses
an already downloaded host interpreter; NAUTILUS_ANDROID_DEPENDENCIES points
to native libraries built for the selected target ABI, never host libraries.
"""
from pathlib import Path
import os
import cibuildwheel.platforms.android as android
from cibuildwheel.__main__ import main

host_python = os.environ.get('NAUTILUS_BUILD_PYTHON')
if host_python:
    android.create_python_build_standalone_environment = lambda version, temp_dir, cache_dir: Path(host_python)

original_setup = android.setup_android_env


def setup(config, python_dir, build_env):
    env = original_setup(config, python_dir, build_env)
    # cibuildwheel's Android setup replaces user LDFLAGS with CPython's flags.
    # Append the target dependency directory after that setup, keeping its flags.
    prefix = os.environ.get('NAUTILUS_ANDROID_DEPENDENCIES')
    if prefix:
        env['LDFLAGS'] += ' -L' + prefix + '/lib'
        env['CFLAGS'] += ' -I' + prefix + '/include'
    return env


android.setup_android_env = setup
main()
