import json
import sys
import types

import pytest

from app.android_artifact_checker import AndroidArtifactChecker


@pytest.mark.asyncio
async def test_android_checker_forwards_live_steps_from_the_private_view(monkeypatch):
    check = {"op": "visible", "selector": "#board"}
    receipt = {
        "contract": "interaction/1",
        "parent_digest": None,
        "candidate_digest": "candidate",
        "passed": True,
    }
    messages = [
        {"index": 1, "status": "running"},
        {"index": 1, "status": "succeeded"},
    ]

    class Client:
        closed = False

        def __init__(self, _context, _request):
            self.pending = list(messages)

        def drainProgress(self):
            value = "\n".join(json.dumps(item) for item in self.pending)
            self.pending.clear()
            return value

        def result(self):
            return json.dumps(receipt)

        def close(self):
            self.closed = True

    java = types.ModuleType("java")
    java.jclass = lambda _name: Client
    monkeypatch.setitem(sys.modules, "java", java)
    progress = []

    verdict = await AndroidArtifactChecker(object()).check(
        {"contract": "interaction/1", "checks": [check]}, None, "candidate", progress=progress.append
    )

    assert verdict == receipt
    assert [(item["index"], item["status"], item["selector"]) for item in progress] == [
        (1, "running", "#board"),
        (1, "succeeded", "#board"),
    ]
