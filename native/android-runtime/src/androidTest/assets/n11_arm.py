"""Cut the named synthetic run after its verdict commits and before the model sees it."""
import json
import threading
import time
from pathlib import Path

import local_runtime
from app.harness_journal import HarnessJournal

for _ in range(300):
    host = local_runtime._state or {}
    if host.get('application') and host.get('origin'): break
    time.sleep(.1)
else: raise RuntimeError('N11 App did not start')
app = host['application']
db = app.state.conversations.database
root = Path(db.database_path).parent/'runtime'
original = HarnessJournal.apply_transactional


def stop(journal,key,name,args,action):
    result = original(journal,key,name,args,action)
    if name == 'artifact_verdict' and result.get('passed') is True:
        row = db.fetchone('SELECT m.client_message_id FROM ai_run r JOIN message m ON m.id=r.request_message_id WHERE r.id=?',(journal.run_id,))
        if row and row[0].startswith('n11-cut-'):
            (root/'n11-cut.json').write_text(json.dumps({'run':journal.run_id,'receipt':key,'digest':result['candidate_digest']}))
            threading.Event().wait(150)
            raise RuntimeError('N11 controller did not terminate the fixture')
    return result


HarnessJournal.apply_transactional = stop
(root/'n11-armed').write_text('ready')
threading.Event().wait(240)
raise RuntimeError('N11 setup expired')
