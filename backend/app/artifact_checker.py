"""Run a host-assigned behavior contract in an isolated desktop Chromium."""
from __future__ import annotations

import asyncio
from dataclasses import dataclass
import json
import os
from pathlib import Path
import shutil
import signal

from .harness_model import HarnessToolError


@dataclass(frozen=True)
class DesktopArtifactChecker:
    node: Path
    script: Path
    browser: str | None = None

    @classmethod
    def available(cls, node, root):
        script = root / 'frontend/scripts/artifact-check/run.mjs'
        browser = os.getenv('PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH') or shutil.which('chromium') or shutil.which('google-chrome')
        if (not browser or not Path(browser).is_file() or not script.is_file()
                or not (root / 'frontend/node_modules/@playwright/test').is_dir()):
            return None
        return cls(node, script, browser)

    async def check(self, request, parent_digest, candidate_digest):
        environment = {key: os.environ[key] for key in (
            'HOME', 'PATH', 'TMPDIR', 'TEMP', 'TMP', 'SystemRoot', 'LANG', 'LC_ALL',
            'PLAYWRIGHT_BROWSERS_PATH', 'LD_LIBRARY_PATH') if key in os.environ}
        if self.browser:
            environment['PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH'] = self.browser
        process = await asyncio.create_subprocess_exec(self.node, self.script, env=environment,
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
            start_new_session=os.name == 'posix')
        try:
            payload = json.dumps(request, ensure_ascii=False, allow_nan=False).encode()
            stdout, _ = await asyncio.wait_for(process.communicate(payload), timeout=40)
        except TimeoutError as error:
            raise HarnessToolError('作品运行检查超时') from error
        finally:
            if process.returncode is None:
                # Playwright owns a separate Chromium process group. Give its
                # termination handler a chance to close the browser and profile.
                try:
                    process.terminate()
                    await asyncio.wait_for(process.wait(), timeout=4)
                except TimeoutError:
                    try:
                        if os.name == 'posix':
                            os.killpg(process.pid, signal.SIGKILL)
                        else:
                            process.kill()
                    except ProcessLookupError:
                        pass
                    await process.wait()
                except ProcessLookupError:
                    await process.wait()
        if process.returncode:
            raise HarnessToolError('作品检查宿主不可用')
        try:
            receipt = json.loads(stdout)
        except ValueError as error:
            raise HarnessToolError('作品检查回执无效') from error
        if (not isinstance(receipt, dict) or receipt.get('contract') != request['contract']
                or receipt.get('parent_digest') != parent_digest or receipt.get('candidate_digest') != candidate_digest
                or type(receipt.get('passed')) is not bool):
            raise HarnessToolError('作品检查回执与本轮候选不符')
        return receipt
