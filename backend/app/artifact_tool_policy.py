"""Project the frozen artifact tools onto the current run's durable work state."""
import json
from dataclasses import replace
from functools import partial

from .artifact_revision import MAX_CHECKS, MAX_INSPECTIONS
from .harness_model import HarnessToolError


class ArtifactToolPolicy:
    def __init__(self, journal, tools):
        self.journal = journal
        self.offered = set()
        self.tools = [
            replace(tool, version='artifact-progress/1', check_dispatch=partial(self.check_dispatch, tool.schema['name']))
            for tool in tools
        ]

    def current_names(self):
        # Only verdict bodies are needed. Do not materialize old code or source-backed tool results.
        effects = self.journal.effects(results_for='artifact_verdict')
        started = {row['tool_name'] for row in effects}
        applied = {row['tool_name'] for row in effects if row['state'] == 'applied'}
        names = {'artifact_read'}
        if sum(row['tool_name'] == 'artifact_diagnosis' for row in effects) < MAX_INSPECTIONS:
            names.add('artifact_inspect')
        if applied & {'artifact_standalone', 'artifact_commit'}:
            return names
        if started & {'artifact_new_candidate', 'artifact_standalone'}:
            return names | {'artifact_create', 'artifact_repair'}

        verdicts = [row for row in effects if row['tool_name'] == 'artifact_verdict']
        passed = any(row['state'] == 'applied' and json.loads(row['result_json'])['passed'] for row in verdicts)
        if 'artifact_candidate' not in started:
            names.add('artifact_create')
        if len(verdicts) < MAX_CHECKS and 'artifact_commit' not in started:
            names.update(('artifact_propose', 'artifact_edit'))
        if 'artifact_candidate' in applied and (len(verdicts) < MAX_CHECKS or passed):
            # At the cap the host can still return an existing passing receipt for the identical plan.
            names.add('artifact_verify')
        if passed:
            names.add('artifact_commit')
        return names

    def available(self):
        current = self.current_names()
        schemas = [tool.schema for tool in self.tools if tool.schema['name'] in current]
        self.offered = {schema['name'] for schema in schemas}
        return schemas

    def check_dispatch(self, name):
        if name not in self.offered or name not in self.current_names():
            raise HarnessToolError('当前作品状态不提供此操作，请使用本步骤可用的工具')
