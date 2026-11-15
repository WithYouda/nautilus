"""Private Android process. Observe the actual live widget through Chromium's saved opaque frame."""
from email import policy
from email.parser import BytesParser
from html.parser import HTMLParser
from pathlib import Path
import hashlib
import json
import time
from uuid import uuid4


class SnapshotTooLarge(ValueError):
    pass


class FrameSource(HTMLParser):
    def __init__(self):
        super().__init__()
        self.frames = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == 'iframe' and 'sandbox' in attrs and 'allow-same-origin' not in attrs['sandbox'].split():
            self.frames.append(attrs.get('src'))


def read_frame(filename, origin):
    archive = Path(str(filename))
    if archive.stat().st_size > 8_000_000:
        raise SnapshotTooLarge('作品快照过大')
    message = BytesParser(policy=policy.default).parsebytes(archive.read_bytes())
    pages = [p for p in message.walk() if p.get_content_type() == 'text/html']
    root, = [p for p in pages if p.get('Content-Location') == str(origin) + '/']
    holder = FrameSource()
    holder.feed(root.get_payload(decode=True).decode('utf-8'))
    frame_url, = holder.frames
    if not frame_url or not frame_url.startswith('cid:'):
        raise ValueError('作品帧缺少浏览器标识')
    child, = [p for p in pages if p['Content-ID'] == '<' + frame_url[4:] + '>']
    styles = {}
    for part in message.walk():
        if part.get_content_type() == 'text/css':
            style = part.get_payload(decode=True).decode('utf-8')
            if part['Content-ID']:
                styles['cid:' + str(part['Content-ID']).strip('<>')] = style
            if part['Content-Location']:
                styles[str(part['Content-Location'])] = style
    return child.get_payload(decode=True).decode('utf-8'), styles


def js(value):
    return json.dumps(value, ensure_ascii=True, allow_nan=False)


def same_value(left, right):
    # JSON booleans and numbers are distinct, including inside nested state.
    if type(left) is bool or type(right) is bool:
        return type(left) is type(right) and left == right
    if isinstance(left, list):
        return isinstance(right, list) and len(left) == len(right) and all(same_value(a, b) for a, b in zip(left, right))
    if isinstance(left, dict):
        return isinstance(right, dict) and left.keys() == right.keys() and all(same_value(v, right[k]) for k, v in left.items())
    return left == right


def require(condition, message):
    if not condition:
        raise ValueError(message)


class Interaction:
    def __init__(self, view, request, digest):
        self.view, self.request, self.digest = view, request, digest
        self.spec = json.loads(request['candidate'])
        self.source_location = None
        self.archive_available = True

    def eval(self, code):
        try:
            result = self.view.evaluate(code)
        except Exception as error:
            raise ValueError('WebView 执行页面观察失败（' + type(error).__name__ + '）') from error
        return None if result is None else json.loads(str(result))

    def until(self, condition, message, seconds=2):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            value = condition()
            if value:
                return value
            time.sleep(.06)
        raise ValueError(message)

    def mount(self, answer, spec, digest, initial):
        self.until(lambda: self.eval("typeof window.mountArtifact==='function'"), '作品检查器加载失败', 6)
        data = {'answer': answer, 'spec': spec, 'digest': digest, 'initial': initial,
                'locateSource': answer == 'candidate' and self.request.get('inspect_original') is True
                               and self.request.get('locate_source') is True}
        self.eval('window.mountArtifact(' + js(data) + ')')
        selector = f'[data-check-answer="{answer}"] iframe[data-executed=true]'
        self.until(lambda: self.eval('!!document.querySelector(' + js(selector) + ')'), '作品未完成载入', 4)
        self.healthy()

    def healthy(self):
        issue = self.eval("window.checkerRuntimeError() || (document.querySelector('#root [role=alert]') ? '作品报告了运行错误' : null)")
        if issue and self.request.get('locate_source') and self.request.get('inspect_original'):
            self.source_location = self.eval('window.checkerRuntimeLocation?.(' + js(issue) + ')')
        require(not issue, issue or '作品报告了运行错误')

    def snapshot(self):
        self.eval('window.checkerResetMirror()')
        html, styles = read_frame(self.view.snapshot(), self.view.origin)
        require(self.eval('window.checkerSnapshot(' + js(html) + ',' + js(styles) + ')'), '无法观察作品')

    def observe(self, selector, first=False):
        if self.archive_available:
            try:
                self.snapshot()
            except SnapshotTooLarge:
                raise
            except Exception:
                # OEM WebViews may refuse a private archive or use an unreadable
                # MHTML frame format. Fall back only on capture failure, never
                # on a negative assertion about a successfully observed node.
                self.archive_available = False
        if self.archive_available:
            value = self.eval('window.checkerObserve(' + js(selector) + ',' + js(first) + ')')
        else:
            value = self.fields(selector, first, observation='element').get('node')
        require(isinstance(value, dict), '选择器无效')
        return value

    def fields(self, selector=None, first=False, range_value=None, relative_to=None, observation=None):
        key = uuid4().hex
        self.until(lambda: self.eval('window.measureLogicalState(' + ','.join(js(arg) for arg in (key, selector, first, range_value, relative_to, observation)) + ')'), '作品观察通道未就绪', 1)
        self.until(lambda: self.eval('window.measuredState?.key===' + js(key)), '无法读取作品逻辑状态')
        return self.eval('window.measuredState')

    def state(self):
        return self.fields()['state']

    def touch_target(self, selector, node, first=False):
        require(node.get('visible') and node.get('enabled'), '目标不可点击')
        sample = self.fields(selector, first)
        target = sample['target']
        require(target and target['id'] == node['id'] and target['tag'] == node['tag'], '目标已变化或被遮挡')
        point = self.eval('window.checkerTouchPoint(' + js(target['x']) + ',' + js(target['y']) + ')')
        require(point, '目标在触摸区域之外')
        return point, sample

    def click(self, selector, node, first=False):
        point, sample = self.touch_target(selector, node, first)
        self.view.tap(*point)
        def delivered():
            receipt = self.eval('window.checkerTouchReceipt()')
            return receipt if receipt and receipt['serial'] > sample['touchSerial'] else None
        receipt = self.until(delivered, '本机未收到这次点击')
        require(receipt['intended'], '实际点击目标与选择器不符')

    def reload(self):
        before = self.fields()
        self.eval('window.beforeCheckReload=true')
        self.view.reload()
        self.until(lambda: self.eval("!window.beforeCheckReload && typeof window.mountArtifact==='function'"), '刷新失败', 6)
        self.mount('candidate', self.spec, self.digest, self.request['initial'])
        def restored():
            after = self.fields()
            return same_value(after['state'], before['state']) and same_value(after['controls'], before['controls'])
        self.until(restored, '刷新未恢复原状态或控件值')

    def action(self, item):
        op = item['op']
        if op == 'reload':
            self.reload()
        elif op == 'state':
            expected = json.loads(item['value'])
            self.until(lambda: same_value(self.state(), expected), '状态与断言不同')
        elif op == 'horizontal_span':
            verdict = {}
            def measured():
                nonlocal verdict
                rects = self.fields(item['selector'],relative_to=item['relative_to'])['rects']
                args = [*rects, item['start'], item['end']]
                verdict = self.eval('window.horizontalSpan(' + ','.join(js(v) for v in args) + ')')
                return verdict['passed']
            try:
                self.until(measured, '横向位置不符')
            except ValueError as error:
                raise ValueError(verdict.get('detail',str(error))) from error
        elif op in ('click', 'fill'):
            node = self.until(lambda: (n if (n := self.observe(item['selector'])).get('visible') else None),
                              '目标缺失、不唯一或不可操作')
            if op == 'fill' and node.get('tag') == 'input' and node.get('type') == 'range':
                self.touch_target(item['selector'], node)
                value = item['value'].strip()
                require(self.fields(item['selector'],range_value=value)['rangeFilled'], '滑块不能取这个值')
                self.until(lambda: self.control_value(item['selector'], value), '滑块未保留指定值')
                self.healthy()
                return
            self.click(item['selector'], node)
            if op == 'fill':
                require(node['tag'] in ('input', 'textarea') and node.get('type') not in ('file','password'),
                        '目标不是可填写控件')
                index = self.control_index(item['selector'], node)
                self.until(lambda: self.fields()['focused'] == index, '目标输入框未获得焦点')
                require(self.view.fill(item['value']), '无法在目标输入文字')
                # Chromium's archive can redact live form values. Confirm the native input
                # reached the intended live control in the opaque frame.
                self.until(lambda: self.control_value(item['selector'], item['value']), '输入值没有保存')
        else:
            def asserted():
                self.healthy()
                node = self.observe(item['selector'])
                if op == 'absent':
                    return node['count'] == 0
                if node['count'] != 1:
                    return False
                if op == 'visible':
                    return node['visible']
                if op == 'text':
                    return ' '.join(node['text'].split()) == ' '.join(item['value'].split())
                if op == 'value':
                    return self.control_value(item['selector'], item['value'], node)
                return False
            try:
                self.until(asserted, '目标与' + op + '断言不同')
            except ValueError as error:
                if op == 'text' and str(error) == '目标与text断言不同':
                    observed = self.observe(item['selector'])
                    raise ValueError('文本断言不同，实际为 ' + str(observed.get('text', '目标缺失或不唯一'))[:160]) from error
                raise
        self.healthy()

    def control_index(self, selector, node):
        if 'controlIndex' in node:
            return node['controlIndex']
        return self.eval('window.checkerControlIndex(' + js(selector) + ')')

    def control_value(self, selector, expected, node=None):
        node = node or self.observe(selector)
        if node.get('count') != 1 or node.get('tag') not in ('input','textarea','select'):
            return False
        # Match the independently archived element to the corresponding real
        # control, whose live value may be omitted by Chromium's serializer.
        index = self.control_index(selector, node)
        controls = self.fields()['controls']
        if index is None or not 0 <= index < len(controls):
            return False
        field_id, name, value, _ = controls[index]
        return field_id == node['id'] and name == node['name'] and value == expected

    def compatibility(self):
        parent = self.request['parent_spec']
        if parent is None or self.request['initial'] is not None or not all('nautilusState' in (spec.get('jsFunctions','') + ''.join(spec.get('jsExpressions',[]))) for spec in (parent, self.spec)):
            return None
        selectors = list(dict.fromkeys([c['selector'] for c in self.request['checks'] if c['op'] == 'click']
                                       + ['[role=gridcell]', '[aria-pressed]']))[:5]
        def changed(selector, before, old):
            node = self.observe(selector, True)
            state = self.state()
            return (node, state) if node.get('marker') != before and not same_value(state, old) and state is not None else None
        self.mount('probe-parent', parent, self.request['parent_digest'], None)
        for selector in selectors:
            node = self.observe(selector, True)
            if 'marker' not in node:
                return None  # Cross-version state inheritance requires the independent archive marker.
            if not node.get('visible') or not node.get('enabled'):
                continue
            original, before = self.state(), node['marker']
            self.click(selector, node, True)
            try:
                updated, sample = self.until(lambda: changed(selector, before, original), '未观察到状态变化', .8)
            except ValueError:
                continue
            self.mount('probe-empty', self.spec, self.digest, None)
            node = self.observe(selector, True)
            if node.get('marker') != before or not node.get('visible'):
                return None
            self.click(selector, node, True)
            updated_new, written = self.until(lambda: changed(selector, before, None), '新版没有对应变化', .8)
            if updated_new['marker'] != updated['marker']:
                return None
            shape = self.eval('window.describeState(' + js(written) + ')')
            if not shape:
                return None
            inherited = self.eval('window.compatibleState(' + js(sample) + ',' + js(shape) + ')')
            if not same_value(inherited, written):
                return None
            self.mount('probe-seeded', self.spec, self.digest, {'state':inherited, 'controls':[]})
            if self.observe(selector, True).get('marker') == updated['marker'] and same_value(self.state(), inherited):
                return shape
            return None
        return None


def check(view, raw):
    request = json.loads(str(raw))
    digest = hashlib.sha256(request['candidate'].encode()).hexdigest()
    result = {'contract': request['contract'], 'parent_digest': request['parent_digest'],
              'candidate_digest': digest, 'passed': False, 'steps': []}
    stage = 'browser'
    run = None
    try:
        require(request['contract'] == 'interaction/1', '检查合同无效')
        run = Interaction(view, request, digest)
        checks = request['checks']
        if checks and not any(c['op'] in ('text','value','visible','state','horizontal_span') for c in checks):
            stage = 'parent_removal_target'
            run.mount('parent', request['parent_spec'], request['parent_digest'], None)
            require(any(run.observe(c['selector'])['count'] for c in checks if c['op'] == 'absent'),
                    '移除检查需命中原作品的元素')
        stage = 'render'
        run.mount('candidate', run.spec, digest, request['initial'])
        require(run.fields(observation='rendered').get('rendered') is True, '作品没有可见内容')
        if request['initial'] is not None:
            require(same_value(run.state(), request['initial']['state']), '已提交的作品状态未恢复')
        result['steps'].append(stage)
        for i, item in enumerate(checks, 1):
            stage = f"{i}.{item['op']}"
            view.reportProgress(json.dumps({'index': i, 'status': 'running'}, ensure_ascii=False))
            try:
                run.action(item)
            except Exception as error:
                view.reportProgress(json.dumps({'index': i, 'status': 'failed',
                                                'feedback': str(error)[:600]}, ensure_ascii=False))
                raise
            result['steps'].append(stage)
            view.reportProgress(json.dumps({'index': i, 'status': 'succeeded'}, ensure_ascii=False))
        stage = 'reload_state'
        run.reload()
        result['steps'].append(stage)
        try:
            shape = None if request.get('inspect_original') else run.compatibility()
        except ValueError:
            shape = None
        if shape:
            result['local_state_shape'] = shape
        result['passed'] = True
    except Exception as error:
        if run is not None and run.source_location:
            result['source_location'] = run.source_location
        result.update(failed_step=stage, detail=str(error)[:320] if isinstance(error, ValueError) else 'WebView 检查出错（' + type(error).__name__ + '）')
    return json.dumps(result, ensure_ascii=False)
