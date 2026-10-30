"""Worker-only capture wrapper. Isolation and final validation live outside it."""
import base64
import io
import json
import os
from pathlib import Path
import sys
import traceback


def _execute_json(request_json):
    request = json.loads(request_json)
    maximum = request['max_output_bytes']
    capacity_message = '本机当前可用内存不足以完整处理本次运行的输出，请缩小输出范围后重试。原始内容没有截断。'
    used = 0
    exceeded = False

    class OutputLimit(BaseException):
        pass

    def reserve(size):
        nonlocal used, exceeded
        if exceeded or used + size > maximum:
            exceeded = True
            raise OutputLimit()
        used += size

    class RawCapture(io.BytesIO):
        def write(self, value):
            reserve(len(value))
            return super().write(value)

        def close(self):
            # User code can close its stream without discarding captured output.
            pass

    class Capture(io.TextIOBase):
        def __init__(self):
            self.buffer = RawCapture()

        @property
        def encoding(self):
            return 'utf-8'

        def writable(self):
            return True

        def write(self, value):
            self.buffer.write(value.encode('utf-8', errors='replace'))
            return len(value)

        def flush(self):
            pass

        def close(self):
            pass

        def text(self):
            return self.buffer.getvalue().decode('utf-8', errors='replace')

    class FigureBuffer(io.BytesIO):
        def write(self, value):
            nonlocal exceeded
            size = max(self.getbuffer().nbytes, self.tell() + len(value))
            if used + 4 * ((size + 2) // 3) > maximum:
                exceeded = True
                raise OutputLimit()
            return super().write(value)

    Path('/work').mkdir(exist_ok=True)
    os.chdir('/work')
    os.environ.update(MPLBACKEND='Agg', MPLCONFIGDIR='/work/.matplotlib', HOME='/work')
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    figures = []

    def show(*args, **kwargs):
        nonlocal exceeded
        for number in plt.get_fignums():
            figure = plt.figure(number)
            width, height = figure.canvas.get_width_height()
            if width * height * 4 > maximum:
                exceeded = True
                raise OutputLimit()
            with FigureBuffer() as target:
                figure.savefig(target, format='png')
                encoded = base64.b64encode(target.getvalue()).decode('ascii')
            reserve(len(encoded))
            figures.append(encoded)
        plt.close('all')

    plt.show = show
    output, errors = Capture(), Capture()
    previous = sys.stdin, sys.stdout, sys.stderr
    exit_code = 0
    try:
        sys.stdin, sys.stdout, sys.stderr = io.StringIO(request['stdin'], newline=None), output, errors
        Path('/work/main.py').write_text(request['code'], encoding='utf-8')
        try:
            exec(compile(request['code'], '<学习代码>', 'exec'),
                 {'__name__': '__main__', '__file__': '/work/main.py'})
        except SystemExit as error:
            if error.code is None:
                exit_code = 0
            elif isinstance(error.code, int):
                exit_code = error.code
            else:
                errors.write(str(error.code) + '\n')
                exit_code = 1
        except OutputLimit:
            exit_code = 1
        except BaseException:
            exit_code = 1
            traceback.print_exc(file=errors)
        finally:
            if not exceeded:
                show()
    except OutputLimit:
        exceeded = True
    finally:
        sys.stdin, sys.stdout, sys.stderr = previous
        plt.close('all')
    if exceeded:
        result = dict(exit_code=1, stdout='', stderr=capacity_message, figures=[])
    else:
        result = dict(exit_code=exit_code, stdout=output.text(), stderr=errors.text(), figures=figures)
    encoded = json.dumps(result, ensure_ascii=False, separators=(',', ':'))
    if len(encoded.encode('utf-8')) > maximum:
        encoded = json.dumps(dict(exit_code=1, stdout='', stderr=capacity_message, figures=[]),
                             ensure_ascii=False, separators=(',', ':'))
    return encoded
