"""Personal filing for the two real learning-room conversation stores."""
import json
import sqlite3
from uuid import uuid4

from .branch_maps import conversation_title, discussion_title, rename_discussion
from .conversations import ConversationConflict, ConversationError, _now
from .source_runtime import material_guard

DEFAULT_CATEGORIES = (
    ('ai', 'AI学习'), ('math', '数学学习'), ('code', '编程学习'), ('plan', '学习安排'),
    ('calculus', '微积分'), ('algebra', '线性代数'), ('physics', '物理'),
)

class Hub:
    def __init__(self, state, identity):
        self.app, self.identity = state, identity
        self.owner = state.learning.principal(identity).owner_id
        self.chats, self.db = state.conversations, state.learning.database
        self.ensure_categories()

    def ensure_categories(self):
        initialized = """SELECT 1 FROM learning_hub_filter WHERE owner_id=?
            AND json_extract(selection,'$.categories_initialized')=1"""
        if self.db.fetchone(initialized,(self.owner,)):
            return
        with self.db.transaction(immediate=True) as c:
            if c.execute(initialized,(self.owner,)).fetchone():
                return
            c.executemany("""INSERT INTO learning_hub_category(owner_id,id,name) VALUES (?,?,?)
                ON CONFLICT DO NOTHING""", [(self.owner,key,name) for key,name in DEFAULT_CATEGORIES])
            c.execute("""INSERT INTO learning_hub_filter VALUES (?, '{"categories_initialized":true}')
                ON CONFLICT(owner_id) DO UPDATE SET selection=json_set(selection,'$.categories_initialized',json('true'))""",
                (self.owner,))

    def categories(self):
        return [dict(row) for row in self.db.fetchall(
            'SELECT id,name FROM learning_hub_category WHERE owner_id=? ORDER BY rowid', (self.owner,))]

    @material_guard
    def list(self):
        owner = self.owner
        meta = {(r['source'], r['item_id']): r for r in self.db.fetchall(
            'SELECT * FROM learning_hub_item WHERE owner_id=?', (owner,))}
        coach = {r['conversation_id']: r['purged_at'] for r in self.db.fetchall(
            'SELECT conversation_id,purged_at FROM learning_coach_conversation WHERE owner_id=?', (owner,))}
        tasks = {r[0] for r in self.db.fetchall(
            'SELECT conversation_id FROM learning_room_conversation WHERE owner_id=?', (owner,))}
        items = []

        def append(row, source, kind, title, archived, trashed, last):
            item = meta.get((source, row['id']), {})
            items.append(dict(id=row['id'], source=source, kind=kind, title=title,
                status='archived' if archived else 'active',
                collection='trash' if trashed else 'archive' if archived else 'inbox',
                created_at=row['created_at'], last_at=last or row['created_at'],
                category_id=item['category_id'] if item else None,
                pinned=bool(item and item['pinned']), rank=item['rank'] if item else None))

        with self.chats.database._lock:
            for row in self.chats.database.fetchall('SELECT * FROM conversation WHERE identity_id=? ORDER BY rowid DESC', (owner,)):
                identifier = row['id']
                if coach.get(identifier) or (('conversation', identifier) in meta and meta['conversation', identifier]['purged_at']):
                    continue
                kind = ('coach' if identifier in coach else 'task' if identifier in tasks or row['context_scope']=='task'
                        else 'plan' if row['context_scope']=='plan' else 'independent')
                append(row, 'conversation', kind, conversation_title(self.chats.database.connection, row),
                       row['status']=='archived', row['deleted_at'], row['last_message_at'])
        with self.db._lock:
            for row in self.db.fetchall("""SELECT d.*, MAX(COALESCE(t.finished_at,t.created_at)) AS last_at
                    FROM learning_question_discussion d LEFT JOIN learning_discussion_turn t ON t.discussion_id=d.id AND t.status!='purged'
                    WHERE d.owner_id=? AND d.purged_at IS NULL GROUP BY d.id""", (owner,)):
                item = meta.get(('discussion', row['id']))
                append(row, 'discussion', 'discussion', discussion_title(self.db.connection,row),
                       item and item['archived'], item and item['trashed'], row['last_at'])
        prefs = self.db.fetchone('SELECT selection FROM learning_hub_filter WHERE owner_id=?', (owner,))
        filters = json.loads(prefs[0]) if prefs else {}
        filters.pop('categories_initialized',None)
        return dict(items=items, categories=self.categories(), filters=filters or None)

    def category(self, identifier, name):
        with self.db.transaction(immediate=True) as c:
            if identifier and not c.execute('SELECT 1 FROM learning_hub_category WHERE owner_id=? AND id=?',
                                           (self.owner, identifier)).fetchone():
                raise ConversationError('分类不存在')
            if name is None:
                c.execute('UPDATE learning_hub_item SET category_id=NULL WHERE owner_id=? AND category_id=?', (self.owner, identifier))
                stored=c.execute('SELECT selection FROM learning_hub_filter WHERE owner_id=?',(self.owner,)).fetchone()
                if stored:
                    filters=json.loads(stored[0])
                    if 'categories' in filters:
                        filters['categories']=[value for value in filters['categories'] if value!=identifier]
                    c.execute('UPDATE learning_hub_filter SET selection=? WHERE owner_id=?',(json.dumps(filters),self.owner))
                c.execute('DELETE FROM learning_hub_category WHERE owner_id=? AND id=?', (self.owner, identifier))
            else:
                name = name.strip()
                if not name:
                    raise ConversationConflict('请输入分类名称')
                try:
                    if identifier:
                        c.execute('UPDATE learning_hub_category SET name=? WHERE owner_id=? AND id=?', (name, self.owner, identifier))
                    else:
                        identifier = str(uuid4())
                        c.execute('INSERT INTO learning_hub_category VALUES (?,?,?)', (self.owner, identifier, name))
                except sqlite3.IntegrityError as error:
                    raise ConversationConflict('已有同名分类') from error
        return {'id': identifier}

    def require(self, source, identifier):
        if self.db.fetchone('SELECT 1 FROM learning_hub_item WHERE owner_id=? AND source=? AND item_id=? AND purged_at IS NOT NULL',
                            (self.owner,source,identifier)):
            raise ConversationError('对话已永久删除')
        if source == 'discussion':
            row = self.db.fetchone("""SELECT d.purged_at, COALESCE(i.trashed,0) AS trashed, COALESCE(i.archived,0) AS archived
                FROM learning_question_discussion d LEFT JOIN learning_hub_item i
                ON i.owner_id=d.owner_id AND i.source='discussion' AND i.item_id=d.id
                WHERE d.id=? AND d.owner_id=? AND d.purged_at IS NULL""", (identifier, self.owner))
        else:
            row = self.chats.database.fetchone("""SELECT deleted_at IS NOT NULL AS trashed,status='archived' AS archived
                FROM conversation WHERE identity_id=? AND id=?""", (self.owner, identifier))
            coach = self.app.coach_conversations.mapping(self.owner, identifier)
            if coach and coach['purged_at']:
                row = None
        if not row:
            raise ConversationError('对话不存在')
        return row

    def put(self, connection, source, identifier, column, value):
        # Callers choose the column, never the request.
        connection.execute(f"""INSERT INTO learning_hub_item(owner_id,source,item_id,{column}) VALUES (?,?,?,?)
            ON CONFLICT(owner_id,source,item_id) DO UPDATE SET {column}=excluded.{column}""",
            (self.owner, source, identifier, value))

    @material_guard
    def organize(self, source, identifier, operation, value):
        row = self.require(source, identifier)
        if row['trashed']:
            raise ConversationConflict('请先还原这段对话')
        if operation == 'rename':
            if source == 'conversation':
                self.chats.rename_conversation(self.owner,identifier,value)
            else:
                rename_discussion(self.app.discussions,self.identity,identifier,value)
        else:
            with self.db.transaction(immediate=True) as c:
                if operation=='category' and value is not None and not c.execute(
                        'SELECT 1 FROM learning_hub_category WHERE owner_id=? AND id=?', (self.owner,value)).fetchone():
                    raise ConversationError('分类不存在')
                self.put(c,source,identifier,'category_id' if operation=='category' else 'pinned', value)

    @material_guard
    def reorder(self, items):
        keys = [(i.source, i.id) for i in items]
        if len(set(keys)) != len(keys):
            raise ConversationConflict('排序中有重复对话')
        with self.db.transaction(immediate=True) as c:
            for rank, (source, identifier) in enumerate(keys):
                row = self.require(source, identifier)
                if row['trashed'] or row['archived']:
                    raise ConversationConflict('对话列表已变化，请重新排序')
                self.put(c, source, identifier, 'rank', rank)

    @material_guard
    def move(self, source, identifier, action):
        row = self.require(source, identifier)
        if action=='restore':
            from .conversation_hub_purge import KINDS
            from .purge_storage import receipt_path
            coach=source=='conversation' and self.app.coach_conversations.mapping(self.owner,identifier)
            kind='coach_conversation' if coach else KINDS[source]
            if receipt_path(self.db.database_path,self.owner,kind,identifier).exists():
                raise ConversationConflict('永久删除已开始，无法还原。')
        trashed = bool(row['trashed'])
        if action in ('archive', 'unarchive') and trashed:
            raise ConversationConflict('请先还原这段对话')
        if action=='trash' and trashed or action=='restore' and not trashed:
            return
        if source == 'conversation' and action=='trash':
            self.chats.delete_conversation(self.owner,identifier,retain_state=True)
            return
        if source == 'conversation':
            with self.chats.database.transaction(immediate=True) as c:
                if action == 'restore':
                    c.execute('UPDATE conversation SET deleted_at=NULL,updated_at=? WHERE identity_id=? AND id=?',
                              (_now(),self.owner,identifier))
                else:
                    active = c.execute("SELECT 1 FROM ai_run WHERE conversation_id=? AND status IN ('queued','running')", (identifier,)).fetchone()
                    if active:
                        raise ConversationConflict('请先停止这条对话的回答')
                    c.execute('UPDATE conversation SET status=?,updated_at=? WHERE identity_id=? AND id=? AND deleted_at IS NULL',
                              ('archived' if action=='archive' else 'active',_now(),self.owner,identifier))
        else:
            with self.db.transaction(immediate=True) as c:
                if c.execute("SELECT 1 FROM learning_discussion_turn WHERE discussion_id=? AND status='running'", (identifier,)).fetchone():
                    raise ConversationConflict('请先停止这条对话的回答')
                self.put(c,source,identifier,'trashed' if action in ('trash','restore') else 'archived',
                         int(action in ('trash','archive')))

    def filters(self, value):
        with self.db.transaction(immediate=True) as c:
            c.execute("""UPDATE learning_hub_filter SET selection=json_set(?,'$.categories_initialized',json('true'))
                WHERE owner_id=?""", (value.model_dump_json(),self.owner))
