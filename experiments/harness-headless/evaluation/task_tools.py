"""stdio MCP tools for public fixtures (MCP Python SDK 1.30.0)."""
import argparse
import asyncio
import json
from pathlib import Path
import socket

from mcp.server.fastmcp import FastMCP


def call(board, name, **arguments):
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
        connection.settimeout(70 if name == 'terminal' else 50)
        connection.connect(board)
        connection.sendall(json.dumps({'name': name, 'args': arguments}).encode() + b'\n')
        receipt = json.loads(connection.makefile('rb').readline())
    if 'error' in receipt:
        raise ValueError(receipt['error'])
    return receipt['result']


def build(board, case):
    server = FastMCP('nautilus-evaluation')
    if board is None:
        @server.tool()
        def read_motion_fixture() -> dict:
            """Read the synthetic motion data if the task requires it."""
            return json.loads(Path(__file__).with_name('n01-data.json').read_text())
        return server

    if case == 'N05':
        @server.tool()
        def artifact_create(code: str | None = None, checks: list[dict] | None = None,
                            base_digest: str | None = None, edits: list[dict] | None = None) -> str:
            """新建作品并实际检查。提交完整定义或修改失败候选，成功即选定。"""
            values = {'code':code,'checks':checks,'base_digest':base_digest,'edits':edits}
            return call(board, 'artifact_create', **{k:v for k,v in values.items() if v is not None})
        return server

    @server.tool(description='读取当前作品、版本及可用的棋子状态。' if case == 'N06' else '读取当前作品、版本及可用的状态。')
    def artifact_read() -> str:
        """读取当前作品、版本及可用的状态。"""
        return call(board, 'artifact_read')

    if case in ('N07','N08'):
        @server.tool()
        def artifact_inspect(parent: str, checks: str) -> str:
            """在原版运行给定的 JSON 检查数组，返回真实动作结果。"""
            return call(board, 'artifact_inspect', parent=parent, checks=checks)

        @server.tool()
        def artifact_verify(parent: str, code: str, checks: str) -> str:
            """提交完整候选 JSON，运行给定 JSON 检查数组。通过的候选可选定。"""
            return call(board, 'artifact_verify', parent=parent, code=code, checks=checks)
    else:
        @server.tool()
        def artifact_verify(parent: str, code: str) -> str:
            """以本次的父版本和完整候选定义JSON字符串实际运行检查。可据失败动作修正。"""
            return call(board, 'artifact_verify', parent=parent, code=code)

    @server.tool()
    def artifact_select(parent: str, candidate_digest: str) -> str:
        """选择已由检查器通过的候选作为本轮评测输出。"""
        return call(board, 'artifact_select', parent=parent, candidate_digest=candidate_digest)

    return server


async def structured_server(board, file):
    from mcp import types
    from mcp.server.lowlevel import Server
    from mcp.server.stdio import stdio_server
    schemas = json.loads(file.read_text())
    if isinstance(schemas, dict):  # Original N05 manifest has a single tool.
        schemas = [schemas]
    names = {schema['name'] for schema in schemas}
    server = Server('nautilus-evaluation')
    @server.list_tools()
    async def available():
        return [types.Tool(name=s['name'],description=s['description'],inputSchema=s['parameters']) for s in schemas]
    @server.call_tool()
    async def invoke(name, arguments):
        if name not in names:
            raise ValueError('没有这个作品工具')
        result = await asyncio.to_thread(call, board, name, **arguments)
        return [types.TextContent(type='text',text=result)]
    async with stdio_server() as (reader, writer):
        await server.run(reader,writer,server.create_initialization_options())


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--board')
    parser.add_argument('--case', choices=('N05','N06','N07','N08','N10','N11','P01','H01','H02'), default='N06')
    parser.add_argument('--schema',type=Path)
    args = parser.parse_args()
    if args.schema:
        asyncio.run(structured_server(args.board,args.schema))
    else:
        build(args.board, args.case).run(transport='stdio')
