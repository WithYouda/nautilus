"""Host-owned content references for exact replay without duplicate source bodies.

Resolvers read existing owned records. They never accept a path, URL or executable
from the model. Every resolved value must still match its admitted digest.
"""
from __future__ import annotations

import copy

from .harness_journal import HarnessJournalError, digest


FORMAT = 'nautilus-harness-references/1'


class PromptReference:
    """Resolve the immutable original prompt through the application's run owner."""
    def __init__(self, run_id, provider, load_messages, *, check, sources):
        self.run_id, self.provider, self.load_messages = run_id, provider, load_messages
        self.check, self.sources = check, list(sources)
        self._basis = None

    def _read(self):
        self.check()
        if self._basis is None:
            from .function_tools import ToolSession
            self._basis = ToolSession(self.provider, self.load_messages()).replay_basis()
        return self._basis

    def resolve(self, reference):
        if (not isinstance(reference, dict) or reference.get('kind') != 'run_prompt'
                or reference.get('run_id') != self.run_id
                or reference.get('component') not in {'messages', 'history', 'system', 'input'}):
            raise HarnessJournalError('invalid_prompt_reference')
        component = reference['component']
        fields = {'kind', 'run_id', 'component'} | ({'index'} if component == 'history' else set())
        if set(reference) != fields:
            raise HarnessJournalError('invalid_prompt_reference')
        value = self._read()[component]
        if component == 'history':
            index = reference['index']
            if type(index) is not int or not 0 <= index < len(value):
                raise HarnessJournalError('invalid_prompt_reference')
            value = value[index]
        return copy.deepcopy(value)

    def admit(self, references):
        basis = self._read()
        for component in ('messages', 'system', 'input'):
            if basis[component]:
                references.admit(basis[component], {'kind': 'run_prompt', 'run_id': self.run_id,
                    'component': component}, sources=self.sources)
        for index, value in enumerate(basis['history']):
            references.admit(value, {'kind': 'run_prompt', 'run_id': self.run_id,
                'component': 'history', 'index': index}, sources=self.sources)

    def refresh(self, references):
        """Rebind the frozen prompt after rejection of the first, unstarted turn."""
        self._basis = None
        self.admit(references)


class HarnessReferences:
    def __init__(self, resolvers, *, check):
        self.resolvers = dict(resolvers)
        self.check = check
        self._values = {}
        self._sources = set()

    @property
    def sources(self):
        return [{'kind': kind, 'id': identifier} for kind, identifier in sorted(self._sources)]

    def admit(self, value, reference, *, sources):
        """Only the host calls this after obtaining an authoritative source value."""
        self.check()
        if not isinstance(value, (str, dict, list)) or not value:
            raise HarnessJournalError('invalid_reference_value')
        if not isinstance(reference, dict) or reference.get('kind') not in self.resolvers:
            raise HarnessJournalError('unknown_reference_kind')
        reference = copy.deepcopy(reference)
        fingerprint = digest(value)
        # Resolve at admission too: a reference must never conceal an invented
        # body or a different owner's value merely because it has a valid shape.
        if digest(self.resolvers[reference['kind']](reference)) != fingerprint:
            raise HarnessJournalError('reference_changed')
        self.include_sources(sources)
        self._values[fingerprint] = reference

    def include_sources(self, sources):
        self.check()
        admitted = set()
        for source in sources:
            if set(source) != {'kind', 'id'} or not all(isinstance(source[key], str) and source[key] for key in source):
                raise HarnessJournalError('invalid_source_references')
            admitted.add((source['kind'], source['id']))
        if not admitted:
            raise HarnessJournalError('reference_source_required')
        self._sources.update(admitted)

    def encode(self, value):
        def visit(item):
            if isinstance(item, (str, dict, list)) and item:
                fingerprint = digest(item)
                reference = self._values.get(fingerprint)
                if reference is not None:
                    return ['reference', copy.deepcopy(reference), fingerprint]
            if isinstance(item, dict):
                return ['object', [[key, visit(child)] for key, child in item.items()]]
            if isinstance(item, list):
                return ['array', [visit(child) for child in item]]
            return ['value', item]
        self.check()
        return {'format': FORMAT, 'value': visit(value)}

    def decode(self, encoded):
        if not isinstance(encoded, dict) or set(encoded) != {'format', 'value'} or encoded['format'] != FORMAT:
            raise HarnessJournalError('invalid_reference_encoding')
        def visit(node):
            if not isinstance(node, list) or not node:
                raise HarnessJournalError('invalid_reference_encoding')
            if node[0] == 'reference' and len(node) == 3:
                reference, expected = node[1:]
                if not isinstance(reference, dict) or reference.get('kind') not in self.resolvers:
                    raise HarnessJournalError('unknown_reference_kind')
                self.check()
                value = self.resolvers[reference['kind']](copy.deepcopy(reference))
                if digest(value) != expected:
                    raise HarnessJournalError('reference_changed')
                self.check()
                # Subsequent checkpoints after a fresh-process decode must keep
                # referring to this value rather than serializing its body again.
                self._values[expected] = copy.deepcopy(reference)
                return copy.deepcopy(value)
            if node[0] == 'value' and len(node) == 2 and not isinstance(node[1], (dict, list)):
                return node[1]
            if node[0] == 'array' and len(node) == 2 and isinstance(node[1], list):
                return [visit(child) for child in node[1]]
            if node[0] == 'object' and len(node) == 2 and isinstance(node[1], list):
                result = {}
                for pair in node[1]:
                    if not isinstance(pair, list) or len(pair) != 2 or not isinstance(pair[0], str) or pair[0] in result:
                        raise HarnessJournalError('invalid_reference_encoding')
                    result[pair[0]] = visit(pair[1])
                return result
            raise HarnessJournalError('invalid_reference_encoding')
        self.check()
        return visit(encoded['value'])
