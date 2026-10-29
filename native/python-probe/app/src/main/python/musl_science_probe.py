"""Fixed scientific-library compatibility check; not a user-code entry point.

The Python filesystem facade is functional emulation, never an isolation or
hard-quota boundary. Native filesystem compatibility still needs a separate
decision/implementation before the complete execution contract can be claimed.
"""
import base64
import importlib.machinery
import io
import json
import os
import stat
import sys
import zipfile


def main():
    directory, bundle = sys.argv[2], sys.argv[1]
    sys.path[:] = [bundle]
    with zipfile.ZipFile(bundle) as archive:
        modules = json.loads(archive.read('_nautilus_native_modules.json'))
        fonts = json.loads(archive.read('_nautilus_fonts.json'))
        cache = json.loads(archive.read('_nautilus_font_cache.json'))
        resources = {name.removeprefix('matplotlib/mpl-data/'): archive.read(name)
                     for name in archive.namelist() if name.startswith('matplotlib/mpl-data/') and not name.endswith('/')}

    class NativeModules:
        def find_spec(self, fullname, path=None, target=None):
            filename = modules.get(fullname)
            if filename:
                loader = importlib.machinery.ExtensionFileLoader(fullname, directory + '/' + filename)
                return importlib.machinery.ModuleSpec(fullname, loader, origin=loader.path)
    sys.meta_path.insert(0, NativeModules())
    from pyfakefs.fake_filesystem_unittest import Patcher
    from pyfakefs.fake_io import FakeIoModule
    raw_open, original_open_code = open, FakeIoModule.open_code
    def open_bundle_code(self, path):
        # CPython 3.12's open_code fallback plus source-line lookup otherwise
        # recurses through fake I/O when the libraries themselves live in a ZIP.
        if path == bundle:
            return raw_open(path, 'rb')
        return original_open_code(self, path)
    FakeIoModule.open_code = open_bundle_code
    with Patcher() as patcher:
        fs = patcher.fs
        fs.add_real_file(bundle, read_only=True)
        fs.add_mount_point('/work', total_size=64*1024*1024)
        fs.create_dir('/runtime/mpl-data')
        for relative, raw in resources.items():
            fs.create_file('/runtime/mpl-data/' + relative, contents=raw, st_mode=stat.S_IFREG | 0o444)
        for name in fonts.values():
            fs.add_real_file(directory + '/' + name, read_only=True)
        for group in ('ttflist', 'afmlist'):
            for entry in cache[group]:
                entry['fname'] = directory + '/' + fonts[entry['fname']]
        fs.create_dir('/work/.matplotlib')
        fs.create_file('/work/.matplotlib/fontlist-v' + str(cache['_version']) + '.json', contents=json.dumps(cache))
        os.chdir('/work')
        os.environ['MPLCONFIGDIR'] = '/work/.matplotlib'
        os.environ['MPLBACKEND'] = 'Agg'
        sys._nautilus_mpl_data = '/runtime/mpl-data'
        import numpy as np
        import pandas as pd
        import matplotlib
        import matplotlib.pyplot as plt
        with open('/work/data.csv', 'w') as target:
            target.write('a,b\n1,2\n3,4\n')
        value = int(pd.read_csv('/work/data.csv')['b'].sum())
        from mpl_toolkits.mplot3d import Axes3D
        figure = plt.figure()
        axes = figure.add_subplot(projection='3d')
        axes.plot([1, 2, 3], [1, 4, 2], [0, 1, 2])
        png = io.BytesIO(); plt.savefig(png, format='png'); plt.close('all')
        native_files = {}
        for name, action in (
            ('numpy_memmap', lambda: np.memmap('/work/array.bin', dtype='int32', mode='w+', shape=(8,))),
            ('sqlite_file', lambda: __import__('sqlite3').connect('/work/test.sqlite3')),
        ):
            try:
                value_object = action()
                native_files[name] = 'ok'
                if hasattr(value_object, 'close'): value_object.close()
            except Exception as error:
                native_files[name] = type(error).__name__
        result = {'python': sys.version.split()[0], 'numpy': np.__version__, 'pandas': pd.__version__,
                  'matplotlib': matplotlib.__version__, 'csv_sum': value, 'axes3d': isinstance(axes, Axes3D),
                  'png': base64.b64encode(png.getvalue()).decode('ascii'), 'native_files': native_files}
    print(json.dumps(result))
