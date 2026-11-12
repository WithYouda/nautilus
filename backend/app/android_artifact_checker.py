"""Bind one check at a time to the private Android verifier process."""
import asyncio
import json

from .harness_model import HarnessToolError


class AndroidArtifactChecker:
    def __init__(self, context):
        self.context = context
        self.slot = asyncio.Lock()

    async def check(self, request, parent_digest, candidate_digest, *, progress=None):
        from java import jclass
        try:
            async with asyncio.timeout(40), self.slot:
                client = jclass('com.nautilus.runtime.ArtifactCheckClient')(self.context, json.dumps(request, ensure_ascii=False))
                try:
                    checks = request.get('checks')

                    def forward_progress(raw_event):
                        event = json.loads(str(raw_event))
                        index, status = event.get('index'), event.get('status')
                        if (type(index) is not int or not isinstance(checks, list) or not 1 <= index <= len(checks)
                                or status not in {'running', 'succeeded', 'failed'}):
                            raise HarnessToolError('本机作品检查进度无效')
                        step = {**checks[index - 1], 'index': index, 'status': status}
                        if isinstance(event.get('feedback'), str):
                            step['feedback'] = event['feedback'][:600]
                        if progress:
                            progress(step)

                    def drain_progress():
                        pending = str(client.drainProgress())
                        for line in pending.splitlines():
                            if line:
                                forward_progress(line)

                    while True:
                        drain_progress()
                        raw = client.result()
                        if raw is not None:
                            drain_progress()
                            break
                        await asyncio.sleep(.045)
                    verdict = json.loads(str(raw))
                finally:
                    client.close()
        except TimeoutError as exc:
            raise HarnessToolError('本机作品运行检查超时') from exc
        except Exception as exc:
            raise HarnessToolError('本机作品检查宿主不可用') from exc
        if (not isinstance(verdict, dict) or verdict.get('contract') != request['contract']
                or verdict.get('parent_digest') != parent_digest or verdict.get('candidate_digest') != candidate_digest
                or type(verdict.get('passed')) is not bool):
            raise HarnessToolError('作品检查回执与本轮候选不符')
        return verdict
