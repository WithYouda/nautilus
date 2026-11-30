-- Learning-room memory and explicit, device-local tool grants.
CREATE TABLE learning_tool_memory (
    owner_id TEXT NOT NULL REFERENCES local_identity(id),
    topic TEXT NOT NULL,
    content TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (owner_id, topic)
);
CREATE TABLE learning_tool_skill (
    owner_id TEXT NOT NULL REFERENCES local_identity(id),
    id TEXT NOT NULL,
    name TEXT NOT NULL,
    content TEXT NOT NULL,
    enabled INTEGER NOT NULL CHECK(enabled IN (0,1)),
    PRIMARY KEY (owner_id, id)
);
CREATE TABLE learning_tool_workspace (
    owner_id TEXT PRIMARY KEY REFERENCES local_identity(id),
    grant_id TEXT NOT NULL,
    root TEXT NOT NULL,
    device TEXT NOT NULL,
    inode TEXT NOT NULL,
    allow_proposals INTEGER NOT NULL CHECK(allow_proposals IN (0,1)),
    UNIQUE(owner_id,grant_id)
);
CREATE TABLE learning_tool_file_proposal (
    id TEXT PRIMARY KEY,
    owner_id TEXT NOT NULL,
    grant_id TEXT NOT NULL,
    path TEXT NOT NULL,
    content TEXT NOT NULL,
    FOREIGN KEY (owner_id,grant_id) REFERENCES learning_tool_workspace(owner_id,grant_id) ON DELETE CASCADE
);
CREATE TABLE learning_tool_mcp (
    owner_id TEXT NOT NULL REFERENCES local_identity(id),
    id TEXT NOT NULL,
    name TEXT NOT NULL,
    bindings TEXT NOT NULL CHECK(json_valid(bindings)),
    PRIMARY KEY (owner_id,id)
);
