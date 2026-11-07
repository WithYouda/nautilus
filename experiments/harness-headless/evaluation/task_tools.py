"""stdio MCP tools for public fixtures (MCP Python SDK 1.30.0)."""
import argparse
import json
from pathlib import Path
import socket

from mcp.server.fastmcp import FastMCP


def build(board, case):
    server = FastMCP('nautilus-evaluation')
    if board is None:
        @server.tool()
        def read_motion_fixture() -> dict:
            """Read the synthetic motion data if the task requires it."""
            return json.loads(Path(__file__).with_name('n01-data.json').read_text())
        return server

    def call(name, **arguments):
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
            connection.settimeout(50)
            connection.connect(board)
            connection.sendall(json.dumps({'name': name, 'args': arguments}).encode() + b'\n')
            receipt = json.loads(connection.makefile('rb').readline())
        if 'error' in receipt:
            raise ValueError(receipt['error'])
        return receipt['result']

    @server.tool(description='读取当前作品、版本及可用的棋子状态。' if case == 'N06' else '读取当前作品、版本及可用的状态。')
    def artifact_read() -> str:
        """读取当前作品、版本及可用的状态。"""
        return call('artifact_read')

    if case == 'N08':
        @server.tool()
        def artifact_inspect(parent: str, checks: str) -> str:
            """在原版运行给定的 JSON 检查数组，返回真实动作结果。"""
            return call('artifact_inspect', parent=parent, checks=checks)

        @server.tool()
        def artifact_verify(parent: str, code: str, checks: str) -> str:
            """提交完整候选 JSON，运行给定 JSON 检查数组。通过的候选可选定。"""
            return call('artifact_verify', parent=parent, code=code, checks=checks)
    else:
        @server.tool()
        def artifact_verify(parent: str, code: str) -> str:
            """以本次的父版本和完整候选定义JSON字符串实际运行检查。可据失败动作修正。"""
            return call('artifact_verify', parent=parent, code=code)

    @server.tool()
    def artifact_select(parent: str, candidate_digest: str) -> str:
        """选择已由检查器通过的候选作为本轮评测输出。"""
        return call('artifact_select', parent=parent, candidate_digest=candidate_digest)

    return server


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--board')
    parser.add_argument('--case', choices=('N06','N08'), default='N06')
    args = parser.parse_args()
    build(args.board, args.case).run(transport='stdio')
