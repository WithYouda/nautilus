package com.nautilus.pythonprobe;

import android.content.Context;
import android.database.Cursor;
import android.database.sqlite.SQLiteDatabase;
import android.database.sqlite.SQLiteDatabaseCorruptException;
import android.database.sqlite.SQLiteException;
import android.system.Os;
import android.system.StructStat;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.File;
import java.io.IOException;
import java.io.InputStream;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.security.MessageDigest;
import java.time.Duration;
import java.time.Instant;
import java.time.LocalDate;
import java.time.ZoneId;
import java.time.ZonedDateTime;
import java.time.format.DateTimeFormatter;
import java.time.temporal.ChronoUnit;
import java.time.zone.ZoneOffsetTransition;
import java.util.ArrayList;
import java.util.Collections;
import java.util.Comparator;
import java.util.HashSet;
import java.util.List;
import java.util.Locale;
import java.util.Objects;
import java.util.Set;

/** Observational projection of one authorized local workspace. All entry points run off the UI thread. */
final class HomeReadModel {
    String teacher, todaySummary, todayTitle, resumeSummary, teacherSummary, timezone;
    Statistics week;

    static final class Statistics {
        final String first, last;
        final long spanSeconds;
        final double[] bins;
        final long[] binMicros;
        final List<List<String>> segments;
        double seconds;
        int days;

        Statistics(LocalDate first, LocalDate last, long spanSeconds, int count) {
            this.first = first.toString();
            this.last = last.toString();
            this.spanSeconds = spanSeconds;
            bins = new double[count];
            binMicros = new long[count];
            segments = new ArrayList<>(Collections.nCopies(count, Collections.emptyList()));
        }
    }

    static HomeReadModel read(Context context) throws Exception {
        return readWorkspace(context, (main, learning, owner, prefs) -> {
            HomeReadModel home = new HomeReadModel();
            home.teacher = prefs.getString("teacher");
            ZoneId zone = preferenceZone(prefs);
            home.timezone = zone.getId();
            Instant now = Instant.now();
            LocalDate today = now.atZone(zone).toLocalDate();
            home.week = statistics(learning, owner, "week", today, null, zone, now);
            ZoneId deviceZone = ZoneId.systemDefault();
            Today tasks = today(learning, owner, now.atZone(deviceZone).toLocalDate(), deviceZone, now);
            home.todayTitle = tasks.title;
            home.todaySummary = "待学 " + tasks.pending + " 项 · 完成 " + tasks.completed + " 项";
            home.resumeSummary = resume(main, learning, owner);
            // A pending suggestion's title depends on live permissions, target availability
            // and purgeable sources. Let the host resolve it when the teacher is opened.
            home.teacherSummary = exists(learning, "SELECT 1 FROM learning_coach_candidate WHERE owner_id=? AND status='pending' LIMIT 1", owner)
                    ? "" : "聊聊你的学习";
            return home;
        });
    }

    static Statistics statistics(Context context, String kind, LocalDate anchor, LocalDate end, String zone) throws Exception {
        return readWorkspace(context, (main, learning, owner, prefs) -> {
            ZoneId current = preferenceZone(prefs);
            if (!current.getId().equals(zone)) throw new IOException("统计时区已变化");
            return statistics(learning, owner, kind, anchor, end, current, Instant.now());
        });
    }

    private static ZoneId preferenceZone(JSONObject prefs) throws Exception {
        return prefs.isNull("zone") ? ZoneId.systemDefault() : ZoneId.of(prefs.getString("zone"));
    }

    private interface Reader<T> {
        T read(SQLiteDatabase main, SQLiteDatabase learning, String owner, JSONObject prefs) throws Exception;
    }

    private static <T> T readWorkspace(Context context, Reader<T> reader) throws Exception {
        String hash = context.getSharedPreferences("home-access", Context.MODE_PRIVATE).getString("sessionHash", "");
        if (hash == null || !hash.matches("[0-9a-f]{64}")) return null;
        File base = context.getFilesDir().getCanonicalFile();
        File root = resolveWorkspace(base);
        if (root == null) return null;
        File mainFile = child(root, "nautilus.sqlite3"), learningFile = child(root, "learning.sqlite3");
        if (!mainFile.isFile() || !learningFile.isFile()) return null;
        StructStat mainStat = Os.stat(mainFile.getPath()), learningStat = Os.stat(learningFile.getPath());
        if (!ready(root, mainFile) || !ready(root, learningFile)) return null;
        try (SQLiteDatabase main = open(mainFile); SQLiteDatabase learning = open(learningFile)) {
            String mainVersion = scalar(main, "PRAGMA data_version"), learningVersion = scalar(learning, "PRAGMA data_version");
            // Enrolled partitions require the protected host binding, transport identity
            // and the running capture/recovery gate (HostBinding.resume).
            String enrolled = "SELECT 1 FROM sqlite_master WHERE type='table' AND name='sync_identity'";
            if (exists(main, enrolled) || exists(learning, enrolled)) return null;
            String session = "SELECT i.id FROM sessions s JOIN local_identity i ON i.id=s.identity_id WHERE s.token_hash=? AND s.revoked_at IS NULL";
            String owner = scalar(main, session, hash);
            if (owner == null) return null;
            String device = scalar(main, "SELECT device_id FROM local_identity WHERE id=?", owner);
            if (!exists(learning, "SELECT 1 FROM local_identity WHERE id=? AND device_id=?", owner, device)) return null;
            File prefFile = child(root, "runtime/home-preferences.json");
            if (!prefFile.isFile()) return null;
            JSONObject prefs = json(prefFile);
            File secrets = child(root, "runtime/credentials/secrets.enc");
            if (!owner.equals(prefs.getString("owner")) || !prefs.getString("digest").equals(digest(secrets))) return null;
            T result = reader.read(main, learning, owner, prefs);
            // data_version compares successive observations on these same read-only
            // connections, including external WAL commits. Inodes also detect file replacement.
            if (!root.equals(resolveWorkspace(base)) || !sameFile(mainFile, mainStat) || !sameFile(learningFile, learningStat)
                    || !ready(root, mainFile) || !ready(root, learningFile) || !prefs.getString("digest").equals(digest(secrets))
                    || !hash.equals(context.getSharedPreferences("home-access", Context.MODE_PRIVATE).getString("sessionHash", ""))
                    || !owner.equals(scalar(main, session, hash)) || !mainVersion.equals(scalar(main, "PRAGMA data_version"))
                    || !learningVersion.equals(scalar(learning, "PRAGMA data_version"))) return null;
            return result;
        }
    }

    private static SQLiteDatabase open(File file) {
        // Android's default corruption handler may delete the database. A failed
        // projection must leave recovery entirely to its owning runtime.
        return SQLiteDatabase.openDatabase(file.getPath(), null,
                SQLiteDatabase.OPEN_READONLY | SQLiteDatabase.NO_LOCALIZED_COLLATORS,
                db -> { throw new SQLiteDatabaseCorruptException("本机数据库需要恢复"); });
    }

    private static File child(File root, String relative) throws IOException {
        File path = new File(root, relative);
        for (File current = path; !current.equals(root); current = current.getParentFile()) {
            if (Files.isSymbolicLink(current.toPath())) throw new IOException("工作区路径不可用");
        }
        return path;
    }

    static String activeProfileId(File base) throws Exception {
        File index = child(base, "business-workspace/profiles.json");
        if (!index.exists()) return "default";
        JSONObject registry = json(index);
        if (!Integer.valueOf(1).equals(registry.opt("version"))) throw new IOException("Invalid profile registry");
        String id = registry.has("active_profile_id") ? registry.getString("active_profile_id") : "default";
        if ("default".equals(id)) return id;
        if (id.matches("[A-Za-z0-9_-]{1,64}")) {
            JSONArray profiles = registry.getJSONArray("profiles");
            for (int i = 0; i < profiles.length(); i++) {
                if (id.equals(profiles.getJSONObject(i).opt("id"))) return id;
            }
        }
        throw new IOException("Unknown active profile");
    }

    static File resolveWorkspace(File base) throws Exception {
        String id = activeProfileId(base);
        if (!"default".equals(id)) return child(base, "business-workspace/profiles/" + id);
        if (child(base, "initial-import-pending.json").exists()) return null;
        File pointer = child(base, "active-workspace.json");
        String name = "business-workspace";
        if (pointer.exists()) {
            JSONObject item = json(pointer);
            String fmt = "business-workspace|imported-workspaces/[a-f0-9]{32}";
            if (item.length() != 4 || !Integer.valueOf(1).equals(item.opt("version"))
                    || !"active".equals(item.opt("phase")) || !item.optString("previous").matches(fmt)) return null;
            name = item.optString("workspace");
            if (!name.matches(fmt)) return null;
        }
        return child(base, name);
    }

    private static boolean sameFile(File path, StructStat original) throws Exception {
        StructStat current = Os.stat(path.getPath());
        return current.st_dev == original.st_dev && current.st_ino == original.st_ino;
    }

    private static boolean ready(File root, File db) throws Exception {
        String directory = "runtime/purge-" + db.getName();
        if (child(root, directory + "/sync-v3-restore/intent.json").exists()) return false;
        for (String suffix : new String[]{"-wal", "-shm", "-journal"}) child(root, db.getName() + suffix);
        File dir = child(root, directory);
        if (!dir.exists()) return true;
        File[] receipts = dir.listFiles((parent, name) -> name.endsWith(".json") && !name.equals("backups.json"));
        if (receipts == null) return false;
        for (File receipt : receipts) {
            if (!"complete".equals(json(child(dir, receipt.getName())).getString("status"))) return false;
        }
        return true;
    }

    private static JSONObject json(File file) throws Exception {
        return new JSONObject(new String(Files.readAllBytes(file.toPath()), StandardCharsets.UTF_8));
    }

    private static String digest(File file) throws Exception {
        MessageDigest hash = MessageDigest.getInstance("SHA-256");
        if (file.exists()) {
            try (InputStream stream = Files.newInputStream(file.toPath())) {
                byte[] bytes = new byte[8192];
                for (int count; (count = stream.read(bytes)) != -1;) hash.update(bytes, 0, count);
            }
        }
        StringBuilder out = new StringBuilder(64);
        for (byte value : hash.digest()) out.append(Character.forDigit(value >>> 4 & 15, 16)).append(Character.forDigit(value & 15, 16));
        return out.toString();
    }

    private static String scalar(SQLiteDatabase db, String query, String... args) {
        try (Cursor cursor = db.rawQuery(query, args)) {
            return cursor.moveToFirst() ? cursor.getString(0) : null;
        }
    }

    private static boolean exists(SQLiteDatabase db, String query, String... args) {
        return scalar(db, query, args) != null;
    }

    private static class Today {
        int pending, completed;
        String title = "", firstId;
        Instant firstDue;
        void add(String id, String name, Instant due, String status, LocalDate day, ZoneId zone) {
            if (!day.equals(due.atZone(zone).toLocalDate()) || status.equals("deferred") || status.equals("skipped")) return;
            if (status.equals("completed")) { completed++; return; }
            pending++;
            if (firstDue == null || due.isBefore(firstDue) || due.equals(firstDue) && id.compareTo(firstId) < 0) {
                firstDue = due; firstId = id; title = name;
            }
        }
    }

    private static final String CURRENT_VERSIONS = " FROM learning_plan p JOIN learning_plan_commitment_state s ON s.owner_id=p.owner_id AND s.plan_id=p.id "
            + "JOIN learning_commitment_version v ON v.owner_id=p.owner_id AND v.plan_id=p.id AND v.id=s.current_version_id "
            + "LEFT JOIN learning_goal g ON g.owner_id=p.owner_id AND g.id=p.goal_id "
            + "LEFT JOIN learning_plan_path_state r ON r.owner_id=p.owner_id AND r.plan_id=p.id ";
    private static final String ACTIVE_PLANS = " WHERE p.owner_id=? AND p.status='active' AND (g.status IS NULL OR g.status IN ('active','hypothesis')) AND COALESCE(r.status,'active')='active'";
    // Current version membership and current placement are independent. Old items without
    // a placement use the due date in the confirmed version; a cleared current date stays null.
    private static final String TASK_PLACEMENTS = " SELECT q.item_id,a.title,CASE WHEN i.id IS NULL THEN q.due ELSE i.future_due_at END,"
            + " CASE WHEN i.id IS NULL THEN 'planned' WHEN act.status='completed' OR d.status='completed' THEN 'completed' ELSE i.status END"
            + " FROM requested q JOIN learning_action a ON a.id=q.action AND a.owner_id=? AND a.status!='cancelled'"
            + " LEFT JOIN learning_commitment_item i ON i.owner_id=a.owner_id AND i.id=q.item_id"
            + " LEFT JOIN learning_delegation d ON d.owner_id=i.owner_id AND d.id=i.delegation_id"
            + " LEFT JOIN learning_action act ON act.owner_id=i.owner_id AND act.id=i.action_id";
    private static final String REQUESTED_ITEMS = "WITH requested(item_id,action,due) AS (";

    private static void addTasks(SQLiteDatabase db, Today result, LocalDate day, ZoneId zone, String items, String[] args) {
        try (Cursor rows = db.rawQuery(REQUESTED_ITEMS + items + ")" + TASK_PLACEMENTS, args)) {
            while (rows.moveToNext()) {
                String due = rows.getString(2);
                if (due != null && !due.isEmpty()) result.add(rows.getString(0), rows.getString(1), instant(due), rows.getString(3), day, zone);
            }
        }
    }

    private static boolean missingJsonSupport(SQLiteException failure) {
        String message = failure.getMessage();
        return message != null && (message.contains("no such table: json_each") || message.contains("no such function: json_"));
    }

    private static void addLegacyTasks(SQLiteDatabase db, Today result, String owner, LocalDate day, ZoneId zone) throws Exception {
        // Older Android SQLite builds may omit JSON1. Feed the same join bounded
        // VALUES batches, keeping even the legacy 999-parameter SQLite limit.
        List<String> args = new ArrayList<>();
        try (Cursor rows = db.rawQuery("SELECT v.data_json" + CURRENT_VERSIONS + ACTIVE_PLANS, new String[]{owner})) {
            while (rows.moveToNext()) {
                JSONArray items = new JSONArray(rows.getString(0));
                for (int i = 0; i < items.length(); i++) {
                    JSONObject item = items.getJSONObject(i);
                    args.add(item.getString("id"));
                    args.add(item.getString("action_id"));
                    args.add(item.isNull("due_at") ? "" : item.getString("due_at"));
                    if (args.size() == 3 * 256) addTaskBatch(db, result, owner, day, zone, args);
                }
            }
        }
        if (!args.isEmpty()) addTaskBatch(db, result, owner, day, zone, args);
    }

    private static void addTaskBatch(SQLiteDatabase db, Today result, String owner, LocalDate day, ZoneId zone, List<String> args) {
        String values = "VALUES " + String.join(",", Collections.nCopies(args.size() / 3, "(?,?,?)"));
        args.add(owner);
        addTasks(db, result, day, zone, values, args.toArray(new String[0]));
        args.clear();
    }

    private static Today today(SQLiteDatabase db, String owner, LocalDate date, ZoneId zone, Instant now) throws Exception {
        Today result = new Today();
        String items = "SELECT json_extract(j.value,'$.id'),json_extract(j.value,'$.action_id'),json_extract(j.value,'$.due_at')"
                + CURRENT_VERSIONS + " CROSS JOIN json_each(v.data_json) j" + ACTIVE_PLANS;
        try {
            addTasks(db, result, date, zone, items, new String[]{owner, owner});
        } catch (SQLiteException failure) {
            if (!missingJsonSupport(failure)) throw failure;
            addLegacyTasks(db, result, owner, date, zone);
        }
        String reviews = "SELECT f.id, f.due_at, f.status FROM learning_delayed_follow_up f "
                + "JOIN learning_raw_artifact r ON r.owner_id=f.owner_id AND r.artifact_id=f.source_artifact_id AND r.content_version=f.source_content_version AND r.fact_event_id=f.source_fact_event_id "
                + "JOIN learning_artifact a ON a.owner_id=r.owner_id AND a.id=r.artifact_id "
                + "WHERE f.owner_id=? AND f.status IN ('scheduled','started') AND f.due_at IS NOT NULL AND f.purged_at IS NULL "
                + "AND a.visibility='visible' AND r.purged_at IS NULL AND r.content IS NOT NULL";
        try (Cursor rows = db.rawQuery(reviews, new String[]{owner})) {
            while (rows.moveToNext()) {
                Instant due = instant(rows.getString(1));
                if (!due.isAfter(now)) result.add(rows.getString(0), "正则匹配判断 · 回访", due, rows.getString(2), date, zone);
            }
        }
        return result;
    }

    // A title is optional on the cold screen. The authenticated host resolves the entire
    // history on entry; never skip an unverified candidate in favor of an older title.
    private static final int RESUME_CANDIDATES = 12;
    private static final int RESUME_MESSAGES = 256;

    private static String resume(SQLiteDatabase main, SQLiteDatabase learning, String owner) throws Exception {
        String query = "SELECT id,title,title_revision,title_source FROM conversation WHERE identity_id=? AND deleted_at IS NULL "
                + "AND context_scope='independent' AND status='active' AND last_message_at IS NOT NULL ORDER BY last_message_at DESC,rowid DESC LIMIT " + (RESUME_CANDIDATES + 1);
        int candidates = 0, remainingMessages = RESUME_MESSAGES;
        try (Cursor chats = main.rawQuery(query, new String[]{owner})) {
            while (chats.moveToNext()) {
                if (++candidates > RESUME_CANDIDATES) return "";
                String id = chats.getString(0);
                if (exists(learning, "SELECT 1 FROM learning_coach_conversation WHERE owner_id=? AND conversation_id=?", owner, id)) continue;
                if (exists(learning, "SELECT 1 FROM learning_room_conversation WHERE owner_id=? AND conversation_id=?", owner, id)) {
                    String activeRoom = "SELECT 1 FROM learning_room_conversation r "
                            + "JOIN learning_session s ON s.id=r.session_id AND s.owner_id=r.owner_id "
                            + "JOIN learning_delegation d ON d.owner_id=s.owner_id AND d.id=s.delegation_id "
                            + "JOIN learning_action a ON a.owner_id=d.owner_id AND a.id=d.action_id "
                            + "JOIN learning_contract_version c ON c.owner_id=s.owner_id AND c.delegation_id=d.id AND c.version=s.contract_version "
                            + "JOIN learning_outcome o ON o.owner_id=c.owner_id AND o.id=d.outcome_id "
                            + "LEFT JOIN learning_action_link l ON l.owner_id=a.owner_id AND l.action_id=a.id "
                            + "LEFT JOIN learning_plan p ON p.owner_id=l.owner_id AND p.id=l.plan_id LEFT JOIN learning_goal g ON g.owner_id=p.owner_id AND g.id=p.goal_id "
                            + "WHERE r.owner_id=? AND r.conversation_id=? AND a.status='open' AND d.status NOT IN ('completed','cancelled') "
                            + "AND (g.status IS NULL OR g.status NOT IN ('completed','paused','archived'))";
                    if (!exists(learning, activeRoom, owner, id)) continue;
                }
                // Probe only the covering (conversation_id, sequence) index before
                // touching any per-run JSON. The budget applies to all visited candidates.
                String count = scalar(main, "SELECT COUNT(*) FROM (SELECT 1 FROM message WHERE conversation_id=? LIMIT ?)",
                        id, Integer.toString(remainingMessages + 1));
                remainingMessages -= Integer.parseInt(count);
                if (remainingMessages < 0) return "";
                if (!readablePath(main, learning, owner, id)) continue;
                String title = chats.getString(1);
                if ("分支对话".equals(title) && chats.getInt(2) == 0 && "manual".equals(chats.getString(3))
                        && exists(main, "SELECT 1 FROM ai_run WHERE conversation_id=? AND json_type(config_snapshot_json,'$.branch_origin')='object' LIMIT 1", id)) {
                    String text = scalar(main, "SELECT content FROM message WHERE conversation_id=? AND role='user' ORDER BY sequence DESC LIMIT 1", id);
                    String flat = text == null ? "" : text.trim().replaceAll("(?U)\\s+", " ");
                    if (flat.isEmpty()) return "新的讨论";
                    return flat.codePointCount(0, flat.length()) <= 60 ? flat : flat.substring(0, flat.offsetByCodePoints(0, 59)) + "…";
                }
                return title;
            }
        } catch (SQLiteException failure) {
            if (!missingJsonSupport(failure)) throw failure;
            return "";
        }
        return "从一个问题开始";
    }

    private static boolean readablePath(SQLiteDatabase main, SQLiteDatabase learning, String owner, String id) throws Exception {
        // Resolve branch membership without loading messages, material text or run snapshots into Java.
        String query = "SELECT m.id,m.role, json_extract(r.config_snapshot_json,'$.source_scope.purged'), NULLIF(json_extract(r.config_snapshot_json,'$.reply'),'{}'), "
                + "json_extract(r.config_snapshot_json,'$.reply.parent_answer_id'), json_extract(r.config_snapshot_json,'$.reply.question_id'), r.request_message_id "
                + "FROM message m LEFT JOIN ai_run r ON r.response_message_id=m.id OR r.request_message_id=m.id WHERE m.conversation_id=? ORDER BY m.sequence";
        java.util.Map<String,String> parents = new java.util.HashMap<>();
        Set<String> available = new HashSet<>();
        String previous = null, leaf = null;
        try (Cursor rows = main.rawQuery(query, new String[]{id})) {
            while (rows.moveToNext()) {
                String node = rows.getString(0), role = rows.getString(1), parent = previous;
                if ("assistant".equals(role)) {
                    parent = rows.isNull(5) ? rows.getString(6) : rows.getString(5);
                    if (parent == null) parent = previous;
                } else if ("user".equals(role) && !rows.isNull(3)) {
                    parent = rows.getString(4);
                }
                parents.put(node, parent); previous = node;
                if (rows.getInt(2) == 0 && (role.equals("user") || role.equals("assistant"))) {
                    available.add(node); leaf = node;
                }
            }
        }
        try (Cursor state = learning.rawQuery("SELECT leaf_id,paths_json FROM learning_conversation_current_state WHERE owner_id=? AND kind='conversation' AND scope_id=?", new String[]{owner,id})) {
            if (state.moveToFirst()) {
                leaf = state.getString(0);
                if (leaf == null ? !available.isEmpty() : !available.contains(leaf)) return false;
                JSONObject paths = new JSONObject(state.getString(1));
                for (java.util.Iterator<String> keys = paths.keys(); keys.hasNext();) {
                    String ancestor = keys.next(), child = paths.getString(ancestor);
                    if (!available.contains(ancestor) || !available.contains(child) || !reaches(parents, available, child, ancestor)) return false;
                }
            }
        }
        return reaches(parents, parents.keySet(), leaf, null);
    }

    private static boolean reaches(java.util.Map<String,String> parents, Set<String> nodes, String child, String ancestor) {
        Set<String> seen = new HashSet<>();
        while (!Objects.equals(child, ancestor)) {
            if (!nodes.contains(child) || !seen.add(child)) return false;
            child = parents.get(child);
        }
        return true;
    }

    private static Instant instant(String value) {
        return java.time.OffsetDateTime.parse(value.replace(' ', 'T')).toInstant();
    }
    private static Instant earlier(Instant a, Instant b) { return a.isBefore(b) ? a : b; }
    private static Instant later(Instant a, Instant b) { return a.isAfter(b) ? a : b; }
    private static final DateTimeFormatter UTC_BOUND = DateTimeFormatter.ofPattern("uuuu-MM-dd'T'HH:mm:ssxxx", Locale.ROOT)
            .withZone(java.time.ZoneOffset.UTC);
    private static final DateTimeFormatter LOCAL_TIME = DateTimeFormatter.ofPattern("uuuu-MM-dd HH:mm:ss xxx", Locale.ROOT);

    private static Statistics statistics(SQLiteDatabase db, String owner, String kind, LocalDate anchor, LocalDate end, ZoneId zone, Instant now) throws Exception {
        if (anchor.getYear() < 1900 || anchor.getYear() > 9998) throw new IllegalArgumentException("日期超出支持范围");
        LocalDate first, last;
        int count;
        switch (kind) {
            case "day": first = anchor; last = anchor.plusDays(1); count = 24; break;
            case "week": first = anchor.minusDays(anchor.getDayOfWeek().getValue()-1); last = first.plusWeeks(1); count = 42; break;
            case "month": first = anchor.withDayOfMonth(1); last = first.plusMonths(1); count = first.lengthOfMonth(); break;
            case "year": first = anchor.withDayOfYear(1); last = first.plusYears(1); count = 12; break;
            case "range":
                if (end == null || end.isBefore(anchor) || end.getYear() > 9998) throw new IllegalArgumentException("日期范围无效");
                first = anchor; last = end.plusDays(1); count = (int) ChronoUnit.DAYS.between(first,last); break;
            default: throw new IllegalArgumentException("统计范围无效");
        }
        Instant low = first.atStartOfDay(zone).toInstant(), high = last.atStartOfDay(zone).toInstant();
        List<Instant[]> intervals = new ArrayList<>();
        String sql = "SELECT i.started_at,i.ended_at FROM study_clock_interval i JOIN study_clock_period p ON p.id=i.period_id "
                + "WHERE p.owner_id=? AND p.status='finished' AND i.ended_at>? AND i.started_at<?";
        try (Cursor rows = db.rawQuery(sql, new String[]{owner, UTC_BOUND.format(low), UTC_BOUND.format(high)})) {
            while (rows.moveToNext()) intervals.add(new Instant[]{instant(rows.getString(0)),instant(rows.getString(1))});
        }
        addExpiredCountdown(db, owner, now, intervals);
        return summarize(kind, first, last, zone, count, low, high, intervals);
    }

    private static void addExpiredCountdown(SQLiteDatabase db, String owner, Instant now, List<Instant[]> intervals) {
        // StudyClock.stats expires a local running countdown before querying finished
        // periods. Compute its exact deadline read-only until the host commits it.
        String countdown = "SELECT p.id,c.duration_seconds FROM study_clock_period p JOIN study_countdown c ON c.period_id=p.id "
                + "WHERE p.owner_id=? AND p.execution_device_id='' AND p.status='running'";
        try (Cursor countdowns = db.rawQuery(countdown, new String[]{owner})) {
            while (countdowns.moveToNext()) {
                List<Instant[]> closed = new ArrayList<>();
                Instant open = null;
                Duration remaining = Duration.ofSeconds(countdowns.getLong(1));
                try (Cursor rows = db.rawQuery("SELECT started_at,ended_at FROM study_clock_interval WHERE period_id=?", new String[]{countdowns.getString(0)})) {
                    while (rows.moveToNext()) {
                        Instant start = instant(rows.getString(0));
                        if (rows.isNull(1)) { open = start; continue; }
                        Instant finish = instant(rows.getString(1));
                        closed.add(new Instant[]{start, finish});
                        remaining = remaining.minus(Duration.between(start, finish));
                    }
                }
                if (open == null) continue;
                Instant deadline = open.plus(remaining.isNegative() ? Duration.ZERO : remaining);
                if (deadline.isAfter(now)) continue;
                intervals.addAll(closed);
                intervals.add(new Instant[]{open, deadline});
            }
        }
    }

    private static Statistics summarize(String kind, LocalDate first, LocalDate last, ZoneId zone, int count,
                                        Instant low, Instant high, List<Instant[]> intervals) {
        Statistics result = new Statistics(first, last, Duration.between(low, high).getSeconds(), count);
        intervals.sort(Comparator.comparing(pair -> pair[0]));
        List<Instant[]> merged = new ArrayList<>();
        for (Instant[] pair : intervals) {
            Instant start = later(low, pair[0]), finish = earlier(high, pair[1]);
            if (!start.isBefore(finish)) continue;
            if (merged.isEmpty() || merged.get(merged.size()-1)[1].isBefore(start)) merged.add(new Instant[]{start,finish});
            else {
                Instant[] lastInterval = merged.get(merged.size()-1);
                lastInterval[1] = later(lastInterval[1],finish);
            }
        }
        long[] micros = result.binMicros;
        Set<LocalDate> days = new HashSet<>();
        for (Instant[] pair : merged) {
            for (Instant start = pair[0]; start.isBefore(pair[1]);) {
                ZonedDateTime local = start.atZone(zone);
                Instant nextHour = local.toLocalDateTime().truncatedTo(ChronoUnit.HOURS).plusHours(1).toInstant(local.getOffset());
                Instant finish = earlier(nextHour, pair[1]);
                ZoneOffsetTransition transition = zone.getRules().nextTransition(start);
                if (transition != null) finish = earlier(finish, transition.getInstant());
                LocalDate date = local.toLocalDate();
                int day = (int) ChronoUnit.DAYS.between(first, date);
                int index;
                switch (kind) {
                    case "day": index = local.getHour(); break;
                    case "week": index = day * 6 + local.getHour() / 4; break;
                    case "year": index = local.getMonthValue()-1; break;
                    default: index = day;
                }
                long elapsed = ChronoUnit.MICROS.between(start, finish);
                micros[index] += elapsed;
                days.add(date);
                List<String> entries = result.segments.get(index);
                if (entries.isEmpty()) { entries = new ArrayList<>(); result.segments.set(index, entries); }
                entries.add(LOCAL_TIME.format(local) + " 至 " + LOCAL_TIME.format(finish.atZone(zone))
                        + " · " + time(elapsed / 1_000_000) + " · 主动计时");
                start = finish;
            }
        }
        long total = 0;
        for (int i = 0; i < count; i++) { result.bins[i] = micros[i] / 1_000_000.0; total += micros[i]; }
        result.seconds = total / 1_000_000.0;
        result.days = days.size();
        return result;
    }

    private static String time(long seconds) {
        return String.format(Locale.ROOT, "%02d:%02d:%02d", seconds / 3600, seconds / 60 % 60, seconds % 60);
    }
}
