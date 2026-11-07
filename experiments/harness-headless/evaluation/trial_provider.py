"""Resolve the explicitly selected desktop trial's default provider in memory."""
import sqlite3

from app.conversations import ConversationService
from app.credentials import CredentialStore


def default_provider(directory):
    connection = sqlite3.connect((directory.resolve() / 'nautilus.sqlite3').as_uri() + '?mode=ro', uri=True)
    connection.row_factory = sqlite3.Row
    try:
        class Reader:
            def fetchone(self, sql, params=()):
                return connection.execute(sql, params).fetchone()
        reader = Reader()
        owner = reader.fetchone('SELECT identity_id FROM provider_profile WHERE deleted_at IS NULL AND enabled=1 ORDER BY is_default DESC LIMIT 1')
        if not owner:
            raise ValueError('missing_provider')
        chats = ConversationService(reader, None, CredentialStore(directory / 'runtime/credentials'))
        return chats.provider_runtime(owner[0])[1]
    finally:
        connection.close()
