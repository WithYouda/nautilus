"""Thin Harbor installation adapter for the unmodified dsh headless client."""
import json
import shlex

from harbor.agents.installed.base import BaseInstalledAgent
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
            'set -o pipefail; . ~/.nvm/nvm.sh && dsh headless --patch ' + patch_path +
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
