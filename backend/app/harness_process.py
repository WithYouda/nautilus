"""Private pipe transport for the original core.

The application owns the fixed executable/script, total deadline and scope;
the core receives only runtime environment variables and host-approved IPC.
"""
from __future__ import annotations

import asyncio
from contextlib import nullcontext
import json
import os
from pathlib import Path
from typing import Callable

from .content_resources import ensure_capacity
from .harness_model import HarnessModelSession
from .harness_journal import HarnessJournalError
from .learning_domain import DomainError
from .providers import ProviderError


class _NullStderr:
    async def read(self, _n: int = -1) -> bytes:
        return b""


class _WarmHarnessHandle:
    """Loopback relay handle presenting the subprocess surface for a pre-warmed child."""

    def __init__(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        self.stdout = reader
        self.stdin = writer
        self.stderr = _NullStderr()
        self._closed = False

    async def wait(self) -> int:
        if not self._closed:
            self._closed = True
            try:
                self.stdin.close()
                await self.stdin.wait_closed()
            except Exception:
                pass
        return 0

    def terminate(self) -> None:
        try:
            self.stdin.close()
        except Exception:
            pass

    def kill(self) -> None:
        self.terminate()


async def _claim_warm_harness():
    if os.environ.get("NAUTILUS_ANDROID_WARM_HARNESS") != "1":
        return None
    try:
        from java import jclass
        raw = jclass("com.nautilus.pythonprobe.LocalRuntimeService").claimWarmHarness()
        if not raw:
            return None
        info = json.loads(str(raw))
        port = int(info["port"])
        token = str(info["token"])
        reader, writer = await asyncio.wait_for(asyncio.open_connection("127.0.0.1", port), timeout=2.0)
        writer.write((token + "\n").encode("ascii"))
        await writer.drain()
        return _WarmHarnessHandle(reader, writer)
    except Exception:
        return None


async def run_harness(session: HarnessModelSession, *, executable: Path, script: Path,
                      cancel: asyncio.Event | None = None, on_chunk: Callable[[dict], None] | None = None,
                      on_activity: Callable[[dict], None] | None = None,
                      timeout: float | None = None) -> dict:
    """Run one original-core child; drain active provider/tools before returning."""
    try:
        process = await _claim_warm_harness()
        if process is None:
            process = await asyncio.create_subprocess_exec(
                str(executable), str(script), stdin=asyncio.subprocess.PIPE,
                env={name: os.environ[name] for name in (
                    'PATH', 'SystemRoot', 'WINDIR', 'TMP', 'TEMP', 'TMPDIR', 'LANG', 'LC_ALL',
                    'LD_LIBRARY_PATH', 'ANDROID_ROOT', 'ANDROID_DATA', 'NODE_COMPILE_CACHE') if name in os.environ},
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    except BaseException as error:
        session.close()
        if session.journal:
            session.journal.mark_result('canceled' if isinstance(error, asyncio.CancelledError) else 'failed')
            session.journal.close()
        raise
    lock = asyncio.Lock()
    operation_lock = asyncio.Lock()
    requests: dict[str, asyncio.Task] = {}
    request_operations = {}
    seen_ids = set()
    host_errors = []
    ready = asyncio.get_running_loop().create_future()
    finished = asyncio.get_running_loop().create_future()
    closing = False
    final_state = 'interrupted'

    async def send(frame):
        body = json.dumps(frame, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()
        ensure_capacity(len(body))
        if not 0 < len(body) <= 0xffffffff:
            raise ProviderError("运行桥消息大小无效", kind="harness_protocol")
        async with lock:
            process.stdin.write(len(body).to_bytes(4, "big") + body)
            await process.stdin.drain()

    async def serve(frame):
        error = None
        key = frame["id"]
        try:
            tool = session.tools.get(frame['params'].get('name')) if frame['op'] == 'tool' else None
            async with nullcontext() if tool and tool.concurrent_safe else operation_lock:
                if frame['op'] == 'storage':
                    if session.journal is None:
                        raise ProviderError('当前运行没有持久存储', kind='harness_protocol')
                    params = frame['params']
                    value = session.journal.rpc(params['operation'], params)
                    await send({'id': key, 'event': value})
                elif frame["op"] == "model":
                    session.check()
                    async for event in session.model_events(frame["params"]):
                        audience = event.pop('audience', None)
                        if on_chunk and audience != 'core':
                            on_chunk(event)
                        # A model-attempt reset is host presentation state.  The
                        # child is still waiting for the same model response and
                        # must only receive actual model events.
                        if audience != 'host' and event.get('type') != 'model-reset':
                            await send({"id": key, "event": event})
                else:
                    session.check()
                    event = await session.execute_tool(frame["params"])
                    await send({"id": key, "event": event})
        except asyncio.CancelledError:
            error = {"code": "canceled", "message": "本轮已取消"}
            if not session.closed and not closing:
                # A host authority/approval cancellation is a run cancellation,
                # not a tool error the model may work around in another step.
                session.closed = True
                await send({'op': 'cancel'})
                current = asyncio.current_task()
                for other_key, task in list(requests.items()):
                    if task is not current and request_operations.get(other_key) != 'storage' and not task.cancelling():
                        task.cancel()
        except ProviderError as exc:
            error = {"code": exc.kind, "message": str(exc)}
        except DomainError as exc:
            error = {'code': exc.code, 'message': '本轮资料或任务范围已不可用：' + exc.code}
        except HarnessJournalError as exc:
            error = {'code': 'journal_' + exc.code, 'message': '执行日志未能完成本步骤：' + exc.code}
        except Exception as exc:
            # An unexpected host failure has no trustworthy tool receipt.
            error = {"code": "harness_host_failed", "message": f"本机运行组件出错（{type(exc).__name__}）。"}
        finally:
            if error is not None:
                host_errors.append({"operation": frame["op"], "code": error["code"],
                                    "message": error["message"], "step": session.steps})
            requests.pop(key, None)
            request_operations.pop(key, None)
            if not closing:
                try:
                    await send({"id": key, "done": True, **({"error": error} if error else {})})
                except (ConnectionError, BrokenPipeError):
                    pass

    async def read():
        try:
            while True:
                header = await process.stdout.readexactly(4)
                size = int.from_bytes(header, "big")
                ensure_capacity(size)
                if size == 0:
                    raise ValueError("Empty child frame")
                frame = json.loads(await process.stdout.readexactly(size))
                if not isinstance(frame, dict):
                    raise ValueError("Invalid child frame")
                if frame.get("op") == "ready":
                    if ready.done() or frame.get("protocol") != 1:
                        raise ValueError("Unsupported child protocol")
                    ready.set_result(True)
                elif frame.get("op") in {"model", "tool", "storage"}:
                    key = frame.get("id")
                    if not isinstance(key, str) or not key or key in seen_ids or not isinstance(frame.get("params"), dict):
                        raise ValueError("Invalid child request")
                    seen_ids.add(key)
                    request_operations[key] = frame['op']
                    requests[key] = asyncio.create_task(serve(frame))
                elif frame.get("op") == "cancel_request":
                    task = requests.get(frame.get("id"))
                    if task and request_operations.get(frame.get('id')) != 'storage' and not task.cancelling():
                        task.cancel()
                elif frame.get('op') == 'activity':
                    activity = frame.get('activity')
                    if (not isinstance(activity, dict) or activity.get('kind') not in {'model_start', 'tool_start', 'tool_end'}
                            or activity['kind'] != 'model_start' and not isinstance(activity.get('call_id'), str)):
                        raise ValueError('Invalid child activity')
                    if on_activity:
                        on_activity(activity)
                elif frame.get("op") == "finished":
                    if finished.done() or frame.get("status") not in {"succeeded", "failed", "canceled"}:
                        raise ValueError("Invalid child terminal state")
                    if frame["status"] == "succeeded" and not session.completed:
                        raise ValueError("Child reported success without a complete provider turn")
                    if session.journal and frame['status'] == 'succeeded':
                        session.journal.assert_live(require_writer=False)
                    finished.set_result(frame)
                else:
                    raise ValueError("Unknown child operation")
        except (asyncio.IncompleteReadError, ConnectionError, ValueError, ProviderError, HarnessJournalError):
            for future in (ready, finished):
                if not future.done():
                    future.set_exception(ProviderError("运行进程连接中断", kind="harness_interrupted"))

    async def discard_stderr():
        # Never retain arbitrary third-party log text as another content archive.
        while await process.stderr.read(65536):
            pass

    async def cancel_run():
        await cancel.wait()
        session.closed = True
        await send({"op": "cancel"})
        for key, task in list(requests.items()):
            if request_operations.get(key) != 'storage' and not task.cancelling():
                task.cancel()

    reader = asyncio.create_task(read())
    stderr = asyncio.create_task(discard_stderr())
    cancel_task = None
    try:
        async with asyncio.timeout(timeout):
            await ready
            await send({"op": "start", "seed": session.seed()})
            if cancel is not None:
                cancel_task = asyncio.create_task(cancel_run())
            result = await finished
            final_state = result['status']
            if session.resuming and session.completed and session.phase == 'complete':
                # A complete host response may be durable before the child has
                # logged its final assistant event. Recover that exact answer.
                result['text'] = ''.join(block['text'] for block in session.blocks if block['type'] == 'text')
            return {**result, "model_steps": session.steps, "usage": session.usage,
                    "tool_executions": session.tool_executions, "host_errors": host_errors}
    finally:
        closing = True
        session.closed = True
        if cancel_task:
            cancel_task.cancel()
            await asyncio.gather(cancel_task, return_exceptions=True)
        tasks = list(requests.values())
        for key, task in list(requests.items()):
            if request_operations.get(key) != 'storage' and not task.cancelling():
                task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        session.close()
        if process.stdin:
            process.stdin.close()
        try:
            await asyncio.wait_for(process.wait(), 3)
        except asyncio.TimeoutError:
            process.terminate()
            try:
                await asyncio.wait_for(process.wait(), 3)
            except asyncio.TimeoutError:
                process.kill()
                await process.wait()
        for task in (reader, stderr):
            if not task.done():
                task.cancel()
        await asyncio.gather(reader, stderr, return_exceptions=True)
        if session.journal:
            session.journal.mark_result(final_state)
            session.journal.close()
        for future in (ready, finished):
            if future.done() and not future.cancelled():
                future.exception()
