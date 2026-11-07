"""N05 external clients use the production creation tool with an isolated, real journal."""
from pathlib import Path
from tempfile import TemporaryDirectory

from app.artifact_checker import DesktopArtifactChecker
from app.artifact_creation import ArtifactCreation
from app.harness_journal import HarnessJournal
from app.harness_model import HarnessTool
from app.interactive_learning import definitions
from app.learning_storage import open_learning_database
from app.sync_work_unit import WorkspaceGate
from n06 import ROOT, sha


class CreationTrial:
    def __init__(self, node, case):
        self.parent, self.selected, self.checks = '', None, []
        self.case = case
        self.checker = DesktopArtifactChecker.available(node, ROOT)
        if not self.checker:
            raise RuntimeError('missing_browser')
        self.temp = TemporaryDirectory(prefix='nautilus-n05-cli-')
        root = Path(self.temp.name)
        self.db = open_learning_database(root/'learning.sqlite3',migrate=True)
        self.gate = WorkspaceGate(root/'writer.lock')
        self.gate.ready = True
        self.db._lock = self.gate.lock
        with self.db.transaction() as conn:
            conn.execute('INSERT INTO local_identity VALUES (?,?,?,?,?,?)',('owner','device','Fixture','UTC','2026-11-07','2026-11-07'))
        self.journal = HarnessJournal(self.db,self.gate,owner='owner',run_id='n05',check=lambda:None,bodies_authorized=True)
        self.journal.begin(scope_kind='conversation',scope_id='fixture',configuration={'task':'N05'},sources=[],host_state={'version':1})
        self.journal.create({'id':'n05','version':1,'createdAt':1})
        self.creator = ArtifactCreation(self.journal,self,lambda:None)
        self.calls = 0

    async def check(self, request, parent_digest, candidate_digest):
        receipt = await self.checker.check(request,parent_digest,candidate_digest)
        self.checks.append({**receipt,'operations':[c['op'] for c in request['checks']]})
        return receipt

    def tools(self):
        tool = self.creator.tool()
        async def execute(args):
            self.calls += 1
            return await self.creator.create(args,'external-'+str(self.calls))
        return [HarnessTool(tool.schema,tool.validate,execute)]

    async def finish(self, text):
        publication = await self.creator.publication(text)
        full = text + (publication[1] if publication else '')
        works = definitions(full)
        if works and (works[0].get('spec') or {}).get('version') == 2:
            self.selected = works[0]['code']

    async def final_grade(self):
        return await self.checker.check({'contract':self.case['grader'],'parent_digest':None,'candidate':self.selected},
                                        None,sha(self.selected))

    def close(self):
        self.db.close()
        self.gate.close()
        self.temp.cleanup()
