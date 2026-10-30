"""One desktop flow: science, isolation, cancellation, then a fresh calculation."""
import argparse
import json
from pathlib import Path
from urllib.parse import urlparse
from playwright.sync_api import sync_playwright

parser = argparse.ArgumentParser()
parser.add_argument('url')
parser.add_argument('--output',default='tmp/nautilus-pyodide-probe/desktop')
args = parser.parse_args()
output = Path(args.output); output.mkdir(parents=True,exist_ok=True)
report = {}; requests = []; errors = []
with sync_playwright() as play:
    browser = play.chromium.launch(executable_path='/home/kingdom/.local/bin/chromium',headless=True)
    page = browser.new_page(viewport={'width':700,'height':760})
    page.set_default_timeout(180000)
    page.on('pageerror',lambda error: errors.append(str(error)))
    page.on('request',lambda request: requests.append(request.url))
    page.goto(args.url)
    page.wait_for_function('window.probe?.ready')
    report['frame'] = page.evaluate('probe.frameChecks')
    assert all(report['frame'].values()), report['frame']
    report['science'] = page.evaluate("probe.run('science').then(({png,...result})=>result)")
    assert report['science']['type']=='done', report['science']
    science = report['science']['result']
    assert science['sum']==10 and science['mean']==2.5 and science['csv_rows']==4 and science['csv_sum']==10
    (output/'chart.png').write_bytes(bytes(page.evaluate('probe.png')))
    report['science_external_requests'] = [url for url in requests if urlparse(url).scheme in ('http','https') and urlparse(url).hostname!='127.0.0.1']
    assert not report['science_external_requests'], report['science_external_requests']
    report['isolation'] = page.evaluate("probe.run('isolation')")
    assert report['isolation']['type']=='done' and all(report['isolation']['result'].values()), report['isolation']
    report['private_requests'] = page.evaluate("fetch('/state').then(r=>r.json()).then(v=>v.private_requests)")
    assert report['private_requests']==0
    page.evaluate("void probe.run('loop')")
    page.wait_for_function("probe.events.some(e=>e.type==='loop-started' && e.id===3)")
    report['cancel'] = page.evaluate("new Promise(resolve=>{const t=performance.now();probe.cancel();const timer=setInterval(()=>{if(probe.result?.type==='cancelled'){clearInterval(timer);resolve({type:probe.result.type,ms:performance.now()-t})}},10)})")
    report['fresh'] = page.evaluate("probe.run('ping')")
    assert report['fresh']['result']['answer']==42
    report['browser'] = browser.version
    report['page_errors'] = errors
    assert not errors, errors
    page.screenshot(path=str(output/'page.png'))
    (output/'result.json').write_text(json.dumps(report,indent=2)+'\n')
    print(json.dumps(report,ensure_ascii=False))
    browser.close()
