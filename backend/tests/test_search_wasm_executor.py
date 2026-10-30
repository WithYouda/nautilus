"""Actual offline browser runner through the existing search result contract."""
import asyncio
from pathlib import Path

import httpx
import pytest

from app.search_scripts import execute_script
from app.search_wasm_executor import SearchAssets, serve_driver

RUNTIME = Path(__file__).resolve().parents[2] / 'tmp/nautilus-search-runtime'
CHROMIUM = Path.home() / '.local/bin/chromium'
pytestmark = pytest.mark.skipif(not (RUNTIME/'quickjs.js').is_file() or not CHROMIUM.is_file(), reason='offline QuickJS/browser not installed')


class BrowserExecutor:
    def __init__(self, page, url):
        self.page, self.url = page, url
    async def run(self, request, *, before_request=None):
        page = self.page
        await page.goto(self.url)
        await page.wait_for_function('window.execution?.ready')
        await page.evaluate('p=>execution.start(p)', request)
        class Driver:
            async def result(self): return await page.evaluate('execution.result')
            async def take(self): return await page.evaluate('execution.take()')
            async def deliver(self, value): await page.evaluate('r=>execution.deliver(r)', value)
        try:
            return await serve_driver(Driver(), request, before_request)
        finally:
            await page.evaluate('execution.destroy()')


def test_real_worker_normalization_approval_denial_and_cancel(monkeypatch):
    from playwright.async_api import async_playwright
    from app import search_wasm_executor as module
    from app.search_script_http import fetch_request
    sent, approved = [], []
    async def handler(request):
        sent.append(request)
        return httpx.Response(200, json={'title':'Fetched title'})
    async def broker(url, options, **kwargs):
        return await fetch_request(url, options, **kwargs,
            resolver=lambda *a,**k:[(None,None,None,None,('93.184.215.14',443))],
            transport=httpx.MockTransport(handler))
    monkeypatch.setattr(module, 'fetch_request', broker)
    async def scenario():
        assets = SearchAssets(RUNTIME)
        try:
            async with async_playwright() as play:
                browser = await play.chromium.launch(executable_path=str(CHROMIUM), headless=True)
                try:
                    page = await browser.new_page()
                    errors = []
                    page.on('pageerror', lambda e: errors.append(str(e)))
                    executor = BrowserExecutor(page, assets.url)
                    script = 'async function search(q,n){const r=await fetch("https://search.example/query",{method:"POST",body:q});const x=await r.json();return {items:[{title:x.title,url:"https://example.org",text:q}]}}'
                    async def approve(request):
                        approved.append(str(request.url))
                        assert not sent
                        await asyncio.sleep(.12)
                    result = await execute_script({'search_script':script},{'query':'合成查询'},
                        {'timeout_seconds':.1},before_request=approve,executor=executor)
                    assert result['items'][0]['text']=='合成查询'
                    assert approved==['https://search.example/query'] and len(sent)==1
                    assert str(sent[0].url)=='https://93.184.215.14/query'
                    sent.clear()
                    denial = ValueError('synthetic authorization denial')
                    async def deny(request): raise denial
                    with pytest.raises(ValueError) as error:
                        await execute_script({'search_script':script},{'query':'deny'},{},before_request=deny,executor=executor)
                    assert error.value is denial and not sent
                    waiting = asyncio.Event()
                    async def wait(request): waiting.set(); await asyncio.Future()
                    task=asyncio.create_task(execute_script({'search_script':script},{'query':'cancel'},{},before_request=wait,executor=executor))
                    await asyncio.wait_for(waiting.wait(),5)
                    task.cancel()
                    with pytest.raises(asyncio.CancelledError): await task
                    assert not sent
                    # Same host remains usable after cancellation, with a new Worker.
                    result=await execute_script({'search_script':'function search(){return {items:[]}}'},{'query':'new'},{},executor=executor)
                    assert result['items']==[] and not errors
                finally: await browser.close()
        finally: assets.close()
    asyncio.run(scenario())
