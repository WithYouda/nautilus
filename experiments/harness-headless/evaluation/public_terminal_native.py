"""Thin Harbor installation adapter for the unmodified dsh headless client."""
import json
import hashlib
from pathlib import Path
import shlex

from harbor.agents.installed.base import BaseInstalledAgent
from harbor.agents.installed.codex import Codex
from harbor.agents.installed.opencode import OpenCode
from harbor.agents.installed.claude_code import ClaudeCode
from harbor.agents.installed.node_install import nvm_node_install_snippet

from native_events import NativeEvents


class DeepSeekInstalledAgent(BaseInstalledAgent):
    @staticmethod
    def name():
        return 'deepseek-harness-native'

    def get_version_command(self):
        return '. ~/.nvm/nvm.sh && dsh --version'

    async def install(self, environment):
        await self.ensure_system_dependencies(environment, ('curl', 'bash', 'nodejs', 'npm'))
        await self.exec_as_agent(environment, command=(
            'set -euo pipefail; ' + nvm_node_install_snippet(24) + ' && '
            'npm install -g ' + shlex.quote('@deepseek-ai/dsh@' + self._version) + ' && dsh --version'))

    async def run(self, instruction, environment, context):
        if self.model_name != 'deepseek-flash':
            raise ValueError('P01 native dsh uses its frozen DeepSeek Flash route')
        # Retain original tools and prompt; bound the experiment to one agent.
        patch = [{'id': name, 'disabled': True} for name in (
            'session-title-llm', 'tool-subagent', 'tool-subagent-fork',
            'tool-subagent-control', 'tool-subagent-list-agents')]
        patch_path = '/installed-agent/p01-tools.json'
        await self.exec_as_agent(environment, command=(
            'printf %s ' + shlex.quote(json.dumps(patch)) + ' > ' + patch_path))
        output = self.environment_logs_dir / 'dsh.jsonl'
        env = {'DEEPSEEK_API_KEY': self._get_env('DEEPSEEK_API_KEY'),
               'DSH_PERMISSION_MODE': 'danger-full-access',
               'DSH_HOME': '/installed-agent/dsh-profile'}
        result = await self.exec_as_agent(environment, command=(
            'set -o pipefail; if [ -f ~/.nvm/nvm.sh ]; then . ~/.nvm/nvm.sh; fi; dsh headless --patch ' + patch_path +
            ' --json -- ' + shlex.quote(instruction) + ' 2>&1 | tee ' + shlex.quote(str(output))), env=env)
        events = NativeEvents('deepseek-harness')
        for line in (result.stdout or '').splitlines():
            try:
                event = json.loads(line)
            except ValueError:
                continue
            if isinstance(event, dict):
                events.accept(event, 0)
        context.metadata = {'requested_model': self.model_name,
                            'reported_model': events.model,
                            'completed': events.completed,
                            'native_tool_calls': len(events.tool_ids),
                            'usage_events': events.usage}
        if not events.completed:
            raise RuntimeError('Native dsh did not emit a completed result; inspect private job log')


class LocalInstall:
    """Reuse pinned installed distributions when external package setup fails.

    Only installation changes; Harbor still owns configuration, native execution,
    transcript conversion and the original task's verifier.
    """
    asset_names = ()
    client_command = ''

    async def install(self, environment):
        root = Path(self._get_env('NAUTILUS_P01_NATIVE_ASSETS'))
        manifest = json.loads((root / 'manifest.json').read_text())
        for name in self.asset_names:
            source = root / name
            with source.open('rb') as stream:
                if hashlib.file_digest(stream, 'sha256').hexdigest() != manifest[name]['sha256']:
                    raise ValueError('Local client distribution changed: ' + name)
            target = '/installed-agent/dsh.tar.gz' if name == 'dsh.tar.gz' else '/usr/local/bin/' + name
            await environment.upload_file(source, target)
            await self.exec_as_root(environment, command='chmod 755 ' + shlex.quote(target))
        if 'dsh.tar.gz' in self.asset_names:
            await self.exec_as_root(environment, command=(
                'mkdir -p /opt/p01-dsh && tar -xzf /installed-agent/dsh.tar.gz -C /opt/p01-dsh && '
                'ln -s /opt/p01-dsh/lib/bin.js /usr/local/bin/dsh'))
        version = await self.exec_as_agent(environment, command=self.client_command + ' --version')
        if self._version not in (version.stdout or '').split():
            raise ValueError('Local installed client version differs from the frozen product')


class LocalCodex(LocalInstall, Codex):
    asset_names = ('codex', 'codex-code-mode-host', 'rg')
    client_command = 'codex'

    async def install(self, environment):
        await super().install(environment)
        await self.exec_as_agent(environment, command='codex-code-mode-host --help')


class LocalOpenCode(LocalInstall, OpenCode):
    asset_names = ('opencode',)
    client_command = 'opencode'


class LocalClaudeCode(LocalInstall, ClaudeCode):
    asset_names = ('claude',)
    client_command = 'claude'


class LocalDeepSeek(LocalInstall, DeepSeekInstalledAgent):
    asset_names = ('node', 'dsh.tar.gz')
    client_command = 'dsh'
