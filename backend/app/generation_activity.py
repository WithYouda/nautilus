"""Platform lifecycle view of existing answer jobs; no new generation scheduler."""
import asyncio
import json


def current(app):
    result = [{'kind':'conversation','id':state.run_id} for state in app.state.ai_runs._runs.values()
              if not state.finished and state.task is not None and not state.task.done()]
    result.extend({'kind':'discussion','id':identifier} for identifier,task in app.state.discussions.tasks.items()
                  if not task.done())
    return sorted(result,key=lambda item:(item['kind'],item['id']))


async def watch(app, notify):
    previous = None
    try:
        while True:
            value = current(app)
            if value != previous:
                notify(json.dumps(value))
                previous = value
            await asyncio.sleep(.25)
    finally:
        notify('[]')


async def stop(app, snapshot):
    wanted = {(item['kind'],item['id']) for item in json.loads(snapshot)}
    jobs = []
    for state in list(app.state.ai_runs._runs.values()):
        if ('conversation',state.run_id) in wanted and not state.finished:
            jobs.append(app.state.ai_runs.cancel(state.identity_id,state.run_id))
    discussion = app.state.discussions
    for identifier,task in list(discussion.tasks.items()):
        if ('discussion',identifier) in wanted and not task.done():
            row = discussion.db.fetchone('''SELECT t.discussion_id,d.owner_id
                FROM learning_discussion_turn t JOIN learning_question_discussion d ON d.id=t.discussion_id
                WHERE t.id=?''',(identifier,))
            if row:
                jobs.append(discussion.cancel({'id':row['owner_id']},row['discussion_id'],identifier))
    if jobs:
        await asyncio.gather(*jobs,return_exceptions=True)
