"""Bind one check at a time to the private Android verifier process."""
import asyncio
import json

from .harness_model import HarnessToolError


class AndroidArtifactChecker:
    def __init__(self, context):
        self.context = context
        self.slot = asyncio.Lock()

    async def check(self, request, parent_digest, candidate_digest):
        from java import jclass
        try:
            async with asyncio.timeout(40), self.slot:
                client = jclass('com.nautilus.runtime.ArtifactCheckClient')(self.context, json.dumps(request, ensure_ascii=False))
                try:
                    while (raw := client.result()) is None:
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
