"""Loaded only in the standalone isolated worker, never in the business interpreter."""
import sys
import importlib.machinery
import _nautilus_extensions

class NativeModules:
    def find_spec(self, fullname, path=None, target=None):
        filename = _nautilus_extensions.modules.get(fullname)
        if filename:
            loader = importlib.machinery.ExtensionFileLoader(fullname, sys._nautilus_native_dir + '/' + filename)
            return importlib.machinery.ModuleSpec(fullname, loader, origin=loader.path)

sys.meta_path.insert(0, NativeModules())


def main():
    import io
    import json
    import os
    import traceback
    payload = json.load(sys.stdin)
    stdout, stderr = io.StringIO(), io.StringIO()
    sys.stdin = io.StringIO(payload.get('stdin', ''))
    sys.stdout, sys.stderr = stdout, stderr
    exit_code = 0
    try:
        exec(compile(payload['code'], '<学习代码>', 'exec'), {'__name__': '__main__'})
    except MemoryError:
        os._exit(137)
    except SystemExit as error:
        exit_code = error.code if isinstance(error.code, int) else 1 if error.code else 0
    except BaseException:
        exit_code = 1
        traceback.print_exc()
    try:
        result = json.dumps({'exit_code': exit_code, 'stdout': stdout.getvalue(), 'stderr': stderr.getvalue(), 'figures': []}, ensure_ascii=False).encode()
        while result:
            count = os.write(1, result)
            result = result[count:]
    except MemoryError:
        os._exit(137)
