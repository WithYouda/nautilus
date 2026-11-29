-- Personal filing metadata. The ordinary conversation keeps its authoritative
-- archive status and deleted_at in the main database.
CREATE TABLE learning_hub_category (
    owner_id TEXT NOT NULL REFERENCES local_identity(id),
    id TEXT NOT NULL,
    name TEXT NOT NULL,
    PRIMARY KEY (owner_id, id),
    UNIQUE (owner_id, name)
);
CREATE TABLE learning_hub_item (
    owner_id TEXT NOT NULL REFERENCES local_identity(id),
    source TEXT NOT NULL CHECK(source IN ('conversation','discussion')),
    item_id TEXT NOT NULL,
    category_id TEXT,
    pinned INTEGER NOT NULL DEFAULT 0 CHECK(pinned IN (0,1)),
    rank INTEGER,
    archived INTEGER NOT NULL DEFAULT 0 CHECK(archived IN (0,1)),
    trashed INTEGER NOT NULL DEFAULT 0 CHECK(trashed IN (0,1)),
    purged_at TEXT,
    PRIMARY KEY (owner_id, source, item_id),
    FOREIGN KEY (owner_id, category_id) REFERENCES learning_hub_category(owner_id, id)
);
CREATE TABLE learning_hub_filter (
    owner_id TEXT PRIMARY KEY REFERENCES local_identity(id),
    selection TEXT NOT NULL CHECK(json_valid(selection))
);
