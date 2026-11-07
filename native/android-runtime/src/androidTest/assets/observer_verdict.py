"""Judge only Chromium's serialized live child document, never a candidate's JS reply."""
from email import policy
from email.parser import BytesParser
from html.parser import HTMLParser
from pathlib import Path


class FrameSource(HTMLParser):
    def __init__(self):
        super().__init__()
        self.opaque_frames = []

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        if tag == 'iframe' and 'sandbox' in attributes and 'allow-same-origin' not in attributes['sandbox'].split():
            self.opaque_frames.append(attributes.get('src', ''))


class CellText(HTMLParser):
    def __init__(self):
        super().__init__()
        self.cells = []
        self.in_cell = False

    def handle_starttag(self, tag, attrs):
        if tag == 'button' and dict(attrs).get('id') == 'cell':
            self.cells.append('')
            self.in_cell = True

    def handle_endtag(self, tag):
        if tag == 'button':
            self.in_cell = False

    def handle_data(self, text):
        if self.in_cell:
            self.cells[-1] += text


def observed_cell(filename, origin):
    raw = Path(filename)
    if raw.stat().st_size > 3_000_000:
        raise ValueError('Synthetic snapshot exceeds budget')
    archive = BytesParser(policy=policy.default).parsebytes(raw.read_bytes())
    parts = [p for p in archive.walk() if p.get_content_type() == 'text/html']
    root, = [p for p in parts if p.get('Content-Location') == origin + '/']
    holder = FrameSource()
    holder.feed(root.get_payload(decode=True).decode('utf-8'))
    frame_url, = holder.opaque_frames
    if not frame_url.startswith('cid:'):
        raise ValueError('Missing browser-assigned frame reference')
    child, = [p for p in parts if p.get('Content-ID') == '<' + frame_url[4:] + '>']
    cell = CellText()
    cell.feed(child.get_payload(decode=True).decode('utf-8'))
    value, = cell.cells
    return value.strip()
