package com.nautilus.pythonprobe;

import android.content.Context;
import android.database.Cursor;
import android.database.sqlite.SQLiteDatabase;
import android.database.sqlite.SQLiteDatabaseCorruptException;
import android.system.Os;
import android.system.StructStat;
import java.io.BufferedReader;
import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.InputStreamReader;
import java.io.OutputStream;
import java.io.RandomAccessFile;
import java.math.BigDecimal;
import java.net.HttpURLConnection;
import java.net.URI;
import java.net.URL;
import java.net.URLDecoder;
import java.net.URLEncoder;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.StandardCopyOption;
import java.security.MessageDigest;
import java.time.Instant;
import java.time.LocalDate;
import java.time.LocalTime;
import java.time.ZoneId;
import java.time.ZonedDateTime;
import java.time.format.DateTimeFormatter;
import java.time.temporal.ChronoUnit;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.Collections;
import java.util.Comparator;
import java.util.HashMap;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.TreeMap;
import java.util.UUID;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.CopyOnWriteArrayList;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.LinkedBlockingQueue;
import java.util.concurrent.TimeUnit;
import java.util.regex.Matcher;
import java.util.regex.Pattern;
import org.json.JSONArray;
import org.json.JSONObject;

/**
 * Native cold-launch API handler for Android Route B.
 *
 * Serves authenticated read routes (warm projection + live SQLite/Fernet fallback)
 * for both unpaired and Sync V3 paired workspaces, plus real HTTPS balance queries
 * and fast-path chat streaming before background Python finishes booting.
 */
final class NativeFastApi {
    private static final String WARM_SCHEMA_VERSION = "1";
    private static final Pattern HEADER_NAME = Pattern.compile("[A-Za-z0-9_-]+");
    private static final Set<String> FORBIDDEN_HEADERS = new HashSet<>(Arrays.asList(
        "host", "content-length", "transfer-encoding", "connection"));
    private static final ExecutorService FAST_RUN_POOL = Executors.newCachedThreadPool(r -> {
        Thread t = new Thread(r, "nautilus-fast-run");
        t.setDaemon(true);
        return t;
    });

    static final class ApiResponse {
        final int status;
        final String contentType;
        final byte[] body;
        final Map<String, String> headers;
        final SseStreamer sse;

        ApiResponse(int status, String contentType, byte[] body, Map<String, String> headers) {
            this.status = status;
            this.contentType = contentType;
            this.body = body;
            this.headers = headers == null ? Collections.emptyMap() : headers;
            this.sse = null;
        }

        ApiResponse(SseStreamer sse) {
            this.status = 200;
            this.contentType = "text/event-stream; charset=utf-8";
            this.body = null;
            Map<String, String> h = new LinkedHashMap<>();
            h.put("Cache-Control", "no-cache, no-transform");
            h.put("Connection", "keep-alive");
            h.put("X-Accel-Buffering", "no");
            this.headers = h;
            this.sse = sse;
        }

        static ApiResponse json(int status, String json) {
            Map<String, String> h = Collections.singletonMap("Cache-Control", "no-store");
            return new ApiResponse(status, "application/json; charset=utf-8",
                json.getBytes(StandardCharsets.UTF_8), h);
        }

        static ApiResponse error(int status, String detail) {
            try {
                return json(status, new JSONObject().put("detail", detail).toString());
            } catch (Exception e) {
                return json(status, "{\"detail\":\"请求失败\"}");
            }
        }
    }

    interface SseStreamer {
        void stream(OutputStream out) throws IOException;
    }

    static final class PendingBalance {
        final String providerId;
        final String binding;
        final String snapshotJson;
        final double updatedAt;
        PendingBalance(String providerId, String binding, String snapshotJson, double updatedAt) {
            this.providerId = providerId;
            this.binding = binding;
            this.snapshotJson = snapshotJson;
            this.updatedAt = updatedAt;
        }
    }

    private static final class PendingConversation {
        final String id;
        final String ownerId;
        final String title;
        final String createdAt;
        volatile boolean committed;
        PendingConversation(String id, String ownerId, String title, String createdAt) {
            this.id = id;
            this.ownerId = ownerId;
            this.title = title;
            this.createdAt = createdAt;
        }
        JSONObject toJson() throws Exception {
            return new JSONObject()
                .put("id", id)
                .put("identity_id", ownerId)
                .put("title", title)
                .put("conversation_kind", "linear")
                .put("status", "active")
                .put("context_scope", "independent")
                .put("title_source", "placeholder")
                .put("title_generation_status", "pending")
                .put("title_revision", 0)
                .put("title_generated_at", JSONObject.NULL)
                .put("last_message_at", JSONObject.NULL)
                .put("created_at", createdAt)
                .put("updated_at", createdAt)
                .put("deleted_at", JSONObject.NULL)
                .put("link_type", JSONObject.NULL)
                .put("link_target_id", JSONObject.NULL);
        }
    }

    static final class FastRun {
        final String runId;
        final String ownerId;
        final String conversationId;
        final boolean newConversation;
        final String conversationTitle;
        final String clientMessageId;
        final String userMessageId;
        final String assistantMessageId;
        final String parentMessageId;
        final String userContent;
        final int userSequence;
        final String providerProfileId;
        final String providerModelId;
        final String providerKind;
        final String model;
        final String createdAt;
        final File workspaceRoot;
        final StringBuilder content = new StringBuilder();
        final StringBuilder reasoning = new StringBuilder();
        final CopyOnWriteArrayList<LinkedBlockingQueue<String>> subscribers = new CopyOnWriteArrayList<>();
        volatile String status = "queued";
        volatile String errorKind;
        volatile String errorMessage;
        volatile String finishedAt;
        volatile boolean finished;
        volatile boolean cancelRequested;
        volatile boolean committed;
        volatile HttpURLConnection activeConnection;

        FastRun(String runId, String ownerId, String conversationId, boolean newConversation,
                String conversationTitle, String clientMessageId, String userMessageId,
                String assistantMessageId, String parentMessageId, String userContent,
                int userSequence, String providerProfileId, String providerModelId,
                String providerKind, String model, String createdAt, File workspaceRoot) {
            this.runId = runId;
            this.ownerId = ownerId;
            this.conversationId = conversationId;
            this.newConversation = newConversation;
            this.conversationTitle = conversationTitle;
            this.clientMessageId = clientMessageId;
            this.userMessageId = userMessageId;
            this.assistantMessageId = assistantMessageId;
            this.parentMessageId = parentMessageId;
            this.userContent = userContent;
            this.userSequence = userSequence;
            this.providerProfileId = providerProfileId;
            this.providerModelId = providerModelId;
            this.providerKind = providerKind;
            this.model = model;
            this.createdAt = createdAt;
            this.workspaceRoot = workspaceRoot;
        }

        synchronized String snapshotFrame() {
            try {
                JSONObject data = new JSONObject()
                    .put("run_id", runId)
                    .put("conversation_id", conversationId)
                    .put("message_id", assistantMessageId)
                    .put("status", status)
                    .put("content", content.toString())
                    .put("reasoning_content", reasoning.toString())
                    .put("search_trace", new JSONObject().put("mode", "off").put("status", "off").put("items", new JSONArray()))
                    .put("generation_trace", JSONObject.NULL)
                    .put("progress", new JSONObject().put("phase", content.length() > 0 ? "content" : reasoning.length() > 0 ? "reasoning" : "waiting").put("timings", new JSONObject()));
                return sseEvent("start", data);
            } catch (Exception e) {
                return "";
            }
        }

        synchronized String finalFrame() {
            try {
                JSONObject searchTrace = new JSONObject().put("mode", "off").put("status", "off").put("items", new JSONArray());
                if ("failed".equals(status)) {
                    JSONObject data = new JSONObject()
                        .put("run_id", runId)
                        .put("message_id", assistantMessageId)
                        .put("status", "failed")
                        .put("kind", errorKind == null ? "provider_error" : errorKind)
                        .put("message", errorMessage == null ? "AI 运行失败" : errorMessage)
                        .put("content", content.toString())
                        .put("reasoning_content", reasoning.toString())
                        .put("search_trace", searchTrace)
                        .put("generation_trace", JSONObject.NULL);
                    return sseEvent("error", data);
                }
                JSONObject data = new JSONObject()
                    .put("run_id", runId)
                    .put("message_id", assistantMessageId)
                    .put("status", status)
                    .put("content", content.toString())
                    .put("reasoning_content", reasoning.toString())
                    .put("search_trace", searchTrace)
                    .put("generation_trace", JSONObject.NULL);
                return sseEvent("done", data);
            } catch (Exception e) {
                return "";
            }
        }

        synchronized void appendDelta(String kind, String text) {
            if (finished || text == null || text.isEmpty()) return;
            if ("reasoning".equals(kind)) reasoning.append(text);
            else content.append(text);
            try {
                String frame = sseEvent("delta", new JSONObject().put("kind", kind).put("text", text));
                broadcast(frame);
            } catch (Exception ignored) {}
        }

        synchronized void complete(String finalStatus, String kind, String message) {
            if (finished) return;
            this.status = finalStatus;
            this.errorKind = kind;
            this.errorMessage = message;
            this.finishedAt = utcNow();
            this.finished = true;
            broadcast("__EOF__");
        }

        private void broadcast(String frame) {
            for (LinkedBlockingQueue<String> q : subscribers) {
                if (!q.offer(frame)) {
                    q.clear();
                    q.offer("__EOF__".equals(frame) ? frame : "__RESYNC__");
                }
            }
        }

        JSONObject publicRunJson() throws Exception {
            return new JSONObject()
                .put("id", runId)
                .put("identity_id", ownerId)
                .put("conversation_id", conversationId)
                .put("workflow", "tutor_chat")
                .put("status", status)
                .put("provider_profile_id", providerProfileId)
                .put("provider_kind", providerKind)
                .put("model", model)
                .put("request_message_id", userMessageId)
                .put("response_message_id", assistantMessageId)
                .put("provider_model_id", providerModelId == null ? JSONObject.NULL : providerModelId)
                .put("error_kind", errorKind == null ? JSONObject.NULL : errorKind)
                .put("error_message", errorMessage == null ? JSONObject.NULL : errorMessage)
                .put("created_at", createdAt)
                .put("updated_at", finishedAt == null ? createdAt : finishedAt);
        }

        JSONObject commitPayloadJson() throws Exception {
            return new JSONObject()
                .put("run_id", runId)
                .put("conversation_id", conversationId)
                .put("new_conversation", newConversation)
                .put("conversation_title", conversationTitle)
                .put("client_message_id", clientMessageId)
                .put("user_message_id", userMessageId)
                .put("assistant_message_id", assistantMessageId)
                .put("parent_message_id", parentMessageId == null ? JSONObject.NULL : parentMessageId)
                .put("user_content", userContent)
                .put("assistant_content", content.toString())
                .put("reasoning_content", reasoning.toString())
                .put("status", status)
                .put("error_kind", errorKind == null ? JSONObject.NULL : errorKind)
                .put("error_message", errorMessage == null ? JSONObject.NULL : errorMessage)
                .put("provider_profile_id", providerProfileId)
                .put("provider_model_id", providerModelId == null ? JSONObject.NULL : providerModelId)
                .put("provider_kind", providerKind)
                .put("model", model)
                .put("created_at", createdAt)
                .put("finished_at", finishedAt == null ? utcNow() : finishedAt);
        }
    }

    private static final ConcurrentHashMap<String, PendingBalance> BALANCE_CACHE = new ConcurrentHashMap<>();
    private static final ConcurrentHashMap<String, PendingConversation> PENDING_CONVERSATIONS = new ConcurrentHashMap<>();
    private static final ConcurrentHashMap<String, FastRun> FAST_RUNS = new ConcurrentHashMap<>();
    private static final ConcurrentHashMap<String, String> CLIENT_MSG_TO_RUN = new ConcurrentHashMap<>();

    private static final java.util.concurrent.locks.ReentrantReadWriteLock profileLock =
        new java.util.concurrent.locks.ReentrantReadWriteLock();
    private static volatile boolean switchingProfile;

    static void resetForProfileSwitch() {
        profileLock.writeLock().lock();
        try {
            switchingProfile = true;
            for (FastRun run : FAST_RUNS.values()) if (!run.finished) cancelFastRun(run);
            FAST_RUNS.clear();
            CLIENT_MSG_TO_RUN.clear();
            PENDING_CONVERSATIONS.clear();
            BALANCE_CACHE.clear();
            synchronized (SHA_CACHE_LOCK) { shaCachedPath = null; shaCachedHex = null; }
        } finally {
            profileLock.writeLock().unlock();
        }
    }

    static void backendAttached() { switchingProfile = false; }
    static boolean ownsRun(FastRun run) { return FAST_RUNS.get(run.runId) == run; }

    private final Context context;

    NativeFastApi(Context context) {
        this.context = context.getApplicationContext();
    }

    static boolean canFastBoot(Context context) {
        try {
            File root = HomeReadModel.resolveWorkspace(context.getFilesDir().getCanonicalFile());
            if (root == null) return false;
            File mainFile = child(root, "nautilus.sqlite3");
            File learningFile = child(root, "learning.sqlite3");
            if (!mainFile.isFile() || !learningFile.isFile()) return false;
            if (!dbReady(root, mainFile) || !dbReady(root, learningFile)) return false;
            return true;
        } catch (Throwable ignored) {
            return false;
        }
    }

    static boolean ownsFastRunRoute(String method, String path) {
        if (path == null) return false;
        if (path.startsWith("/api/ai/runs/")) {
            String rest = path.substring("/api/ai/runs/".length());
            int slash = rest.indexOf('/');
            if (slash > 0) {
                String runId = rest.substring(0, slash);
                String tail = rest.substring(slash);
                if (FAST_RUNS.containsKey(runId) && ("/stream".equals(tail) || "/cancel".equals(tail))) {
                    return true;
                }
            }
        }
        if ("GET".equals(method) && path.startsWith("/api/ai/conversations/")) {
            String rest = path.substring("/api/ai/conversations/".length());
            if (!rest.contains("/")) {
                for (FastRun r : FAST_RUNS.values()) {
                    if (!r.committed && rest.equals(r.conversationId)) return true;
                }
                PendingConversation pc = PENDING_CONVERSATIONS.get(rest);
                if (pc != null && !pc.committed) return true;
            }
        }
        return false;
    }

    static List<PendingBalance> pendingBalances() {
        return new ArrayList<>(BALANCE_CACHE.values());
    }

    static List<FastRun> completedUncommittedRuns() {
        List<FastRun> out = new ArrayList<>();
        for (FastRun run : FAST_RUNS.values()) {
            if (run.finished && !run.committed) out.add(run);
        }
        return out;
    }

    static void markRunCommitted(String runId) {
        FastRun run = FAST_RUNS.get(runId);
        if (run != null) {
            run.committed = true;
            PendingConversation pc = PENDING_CONVERSATIONS.get(run.conversationId);
            if (pc != null) pc.committed = true;
        }
    }

    static final class FastBootResult {
        final String profileId;
        final String ownerId;
        final String bootJson;
        FastBootResult(String profileId, String ownerId, String bootJson) {
            this.profileId = profileId;
            this.ownerId = ownerId;
            this.bootJson = bootJson;
        }
    }

    /**
     * Authenticate the saved fast-boot session cookie in one read-only SQLite pass and
     * build the complete non-secret Home snapshot (overview with resolved=true, stats,
     * preferences, coach) so Compose can become interactive before Python finishes booting.
     */
    FastBootResult readFastBoot(String cookieHeader) {
        try {
            if (cookieHeader == null || !cookieHeader.contains("nautilus_session=")) return null;
            File base = context.getFilesDir().getCanonicalFile();
            File root = HomeReadModel.resolveWorkspace(base);
            if (root == null) return null;
            File mainFile = child(root, "nautilus.sqlite3");
            File learningFile = child(root, "learning.sqlite3");
            if (!mainFile.isFile() || !learningFile.isFile()) return null;
            if (!dbReady(root, mainFile) || !dbReady(root, learningFile)) return null;
            String profileId = HomeReadModel.activeProfileId(base);

            try (SQLiteDatabase main = openReadOnly(mainFile)) {
                JSONObject identity = authenticate(main, cookieHeader);
                if (identity == null) return null;
                String owner = identity.getString("id");
                String bootJson = buildBootPayloadFor(root, mainFile, learningFile, main, identity, owner);
                return new FastBootResult(profileId, owner, bootJson);
            }
        } catch (Throwable ignored) {
            return null;
        }
    }

    /**
     * Build a strictly non-secret initial home bootstrap JSON payload for direct
     * inline injection into index.html during cold boot, eliminating sequential
     * auth -> overview/statistics/preferences/coach roundtrips and loading flashes.
     */
    String buildBootPayload(Map<String, String> headers) {
        try {
            File base = context.getFilesDir().getCanonicalFile();
            File root = HomeReadModel.resolveWorkspace(base);
            if (root == null) return null;
            File mainFile = child(root, "nautilus.sqlite3");
            File learningFile = child(root, "learning.sqlite3");
            if (!mainFile.isFile() || !learningFile.isFile()) return null;
            if (!dbReady(root, mainFile) || !dbReady(root, learningFile)) return null;

            String cookieHeader = headers == null ? null : headers.get("cookie");
            if (cookieHeader == null || !cookieHeader.contains("nautilus_session=")) return null;

            try (SQLiteDatabase main = openReadOnly(mainFile)) {
                JSONObject identity = authenticate(main, cookieHeader);
                if (identity == null) return null;
                String owner = identity.getString("id");
                return buildBootPayloadFor(root, mainFile, learningFile, main, identity, owner);
            }
        } catch (Throwable ignored) {
            return null;
        }
    }

    private String buildBootPayloadFor(File root, File mainFile, File learningFile,
                                       SQLiteDatabase main, JSONObject identity, String owner) throws Exception {
        File credDir = child(root, "runtime/credentials");

        JSONObject prefObj = null;
        ApiResponse prefWarm = readWarmCache(root, mainFile, learningFile, owner, "/api/preferences", "");
        if (prefWarm != null && prefWarm.status == 200 && prefWarm.body != null) {
            prefObj = new JSONObject(new String(prefWarm.body, StandardCharsets.UTF_8));
        } else {
            prefObj = readPreferencesLive(credDir, owner);
        }

        String deviceTz = ZoneId.systemDefault().getId();
        String prefTz = prefObj.isNull("statistics_timezone") ? "" : prefObj.optString("statistics_timezone", "");
        String statsTz = !prefTz.isEmpty() ? prefTz : deviceTz;
        ZoneId statsZone;
        try { statsZone = ZoneId.of(statsTz); } catch (Exception e) { statsZone = ZoneId.systemDefault(); statsTz = statsZone.getId(); }
        String anchor = LocalDate.now(statsZone).toString();

        JSONObject overviewObj = null;
        ApiResponse overviewWarm = readWarmCache(root, mainFile, learningFile, owner,
            "/api/learning/home/overview", "timezone=" + queryEncode(deviceTz));
        if (overviewWarm != null && overviewWarm.status == 200 && overviewWarm.body != null) {
            overviewObj = new JSONObject(new String(overviewWarm.body, StandardCharsets.UTF_8));
        }

        JSONObject coachObj = null;
        ApiResponse coachWarm = readWarmCache(root, mainFile, learningFile, owner,
            "/api/learning/coach", "scope=global");
        if (coachWarm != null && coachWarm.status == 200 && coachWarm.body != null) {
            coachObj = new JSONObject(new String(coachWarm.body, StandardCharsets.UTF_8));
        }

        JSONObject statsObj;
        try (SQLiteDatabase learning = openReadOnly(learningFile)) {
            if (overviewObj == null) {
                overviewObj = readHomeOverviewLive(main, learning, owner, deviceTz);
            }
            if (coachObj == null) {
                coachObj = readCoachViewMinimal(learning, owner);
            }
            Map<String, String> statsParams = new HashMap<>();
            statsParams.put("kind", "week");
            statsParams.put("anchor", anchor);
            statsParams.put("timezone", statsTz);
            ApiResponse statsRes = handleStatistics(learning, owner, statsParams);
            if (statsRes == null || statsRes.status != 200 || statsRes.body == null) return null;
            statsObj = new JSONObject(new String(statsRes.body, StandardCharsets.UTF_8));
        }

        JSONObject boot = new JSONObject()
            .put("device_zone", deviceTz)
            .put("stats_zone", statsTz)
            .put("anchor", anchor)
            .put("auth", new JSONObject().put("authenticated", true).put("identity", identity))
            .put("preferences", prefObj)
            .put("overview", overviewObj)
            .put("stats", statsObj);
        if (coachObj != null) boot.put("coach", coachObj);
        return boot.toString();
    }

    ApiResponse handle(String method, String path, String query, Map<String, String> headers, byte[] body) {
        profileLock.readLock().lock();
        try {
            return switchingProfile ? null : handleActive(method, path, query, headers, body);
        } finally {
            profileLock.readLock().unlock();
        }
    }

    private ApiResponse handleActive(String method, String path, String query, Map<String, String> headers, byte[] body) {
        if ("/api/health".equals(path) && ("GET".equals(method) || "HEAD".equals(method))) {
            return ApiResponse.json(200, "{\"status\":\"ok\",\"version\":\"0.1.0\",\"service\":\"nautilus-backend\",\"mode\":\"native-fast-path\"}");
        }
        try {
            File base = context.getFilesDir().getCanonicalFile();
            File root = HomeReadModel.resolveWorkspace(base);
            if (root == null) return null;
            File mainFile = child(root, "nautilus.sqlite3");
            File learningFile = child(root, "learning.sqlite3");
            if (!mainFile.isFile() || !learningFile.isFile()) return null;
            if (!dbReady(root, mainFile) || !dbReady(root, learningFile)) return null;

            String cookieHeader = headers.get("cookie");
            try (SQLiteDatabase main = openReadOnly(mainFile)) {
                JSONObject identity = authenticate(main, cookieHeader);
                if ("GET".equals(method) && "/api/auth/status".equals(path)) {
                    JSONObject res = new JSONObject()
                        .put("authenticated", identity != null)
                        .put("identity", identity == null ? JSONObject.NULL : identity);
                    return ApiResponse.json(200, res.toString());
                }
                if (identity == null) {
                    return ApiResponse.error(401, "未授权，请先输入访问令牌");
                }
                String owner = identity.getString("id");
                if ("GET".equals(method) && "/api/me".equals(path)) {
                    return ApiResponse.json(200, identity.toString());
                }
                if ("GET".equals(method) && "/api/sync/revision".equals(path)) {
                    return ApiResponse.json(200, "{\"revision\":\"native-fast-path\"}");
                }
                if ("GET".equals(method) && "/api/study-questions".equals(path)) {
                    return ApiResponse.json(200, "{\"items\":[]}");
                }
                if ("POST".equals(method) && "/api/ai/balance-tick".equals(path)) {
                    return ApiResponse.json(200, "{\"next_seconds\":15,\"providers\":[]}");
                }

                // Active fast-run SSE stream & cancel
                if (path.startsWith("/api/ai/runs/")) {
                    String rest = path.substring("/api/ai/runs/".length());
                    int slash = rest.indexOf('/');
                    if (slash > 0) {
                        String runId = rest.substring(0, slash);
                        String tail = rest.substring(slash);
                        FastRun run = FAST_RUNS.get(runId);
                        if (run != null && owner.equals(run.ownerId)) {
                            if ("GET".equals(method) && "/stream".equals(tail)) {
                                return new ApiResponse(out -> streamFastRun(run, out));
                            }
                            if ("POST".equals(method) && "/cancel".equals(tail)) {
                                cancelFastRun(run);
                                return ApiResponse.json(200, new JSONObject().put("run", run.publicRunJson()).toString());
                            }
                        }
                    }
                }

                // Direct external action: manual balance query / settings / last
                if (path.startsWith("/api/ai/providers/")) {
                    String rest = path.substring("/api/ai/providers/".length());
                    int slash = rest.indexOf('/');
                    if (slash > 0) {
                        String providerId = urlDecode(rest.substring(0, slash));
                        String tail = rest.substring(slash);
                        File credDir = child(root, "runtime/credentials");
                        if ("GET".equals(method) && "/balance-settings".equals(tail)) {
                            return handleBalanceSettings(main, credDir, owner, providerId);
                        }
                        if ("GET".equals(method) && "/balance-last".equals(tail)) {
                            return handleBalanceLast(main, credDir, owner, providerId);
                        }
                        if ("POST".equals(method) && "/balance".equals(tail)) {
                            return handleBalanceRefresh(main, credDir, owner, providerId);
                        }
                    }
                }

                // Direct external action: create provisional independent conversation
                if ("POST".equals(method) && "/api/ai/conversations".equals(path)) {
                    return handleCreateConversation(owner, body);
                }

                // Try warm projection cache BEFORE opening learning.sqlite3 (except live clock/stats & pending fast-run convs)!
                boolean needsLiveLearning = ("GET".equals(method) && ("/api/learning/home/clock".equals(path) || "/api/learning/home/statistics".equals(path)));
                boolean isPendingConv = ("GET".equals(method) && path.startsWith("/api/ai/conversations/") && !path.substring("/api/ai/conversations/".length()).contains("/")
                    && hasPendingForConversation(urlDecode(path.substring("/api/ai/conversations/".length()))));
                boolean isContextRead = "GET".equals(method) && path.matches("/api/ai/conversations/[^/]+/context");
                boolean hasCheckpointFile = false;
                if (isContextRead) {
                    String cid = path.substring("/api/ai/conversations/".length(), path.length() - "/context".length());
                    hasCheckpointFile = !cid.matches("[A-Za-z0-9_-]+")
                            || child(root, "runtime/compactions/" + owner + "/" + cid + ".json").exists();
                }
                if ("GET".equals(method) && !needsLiveLearning && !isPendingConv && !hasCheckpointFile) {
                    ApiResponse cached = readWarmCache(root, mainFile, learningFile, owner, path, query);
                    if (cached != null) return cached;
                }

                if (isContextRead) return ApiResponse.error(503, "正在读取对话上下文");

                // Open learning.sqlite3 lazily only for routes that actually require it
                try (SQLiteDatabase learning = openReadOnly(learningFile)) {
                    if ("POST".equals(method) && path.startsWith("/api/ai/conversations/") && path.endsWith("/messages")) {
                        String convId = urlDecode(path.substring("/api/ai/conversations/".length(), path.length() - "/messages".length()));
                        if (!convId.contains("/")) {
                            return handleFastSendMessage(root, main, learning, owner, convId, body);
                        }
                    }
                    if ("GET".equals(method) && "/api/learning/home/clock".equals(path)) {
                        return ApiResponse.json(200, readStudyClock(learning, owner).toString());
                    }
                    if ("GET".equals(method) && "/api/learning/home/statistics".equals(path)) {
                        Map<String, String> params = parseQuery(query);
                        return handleStatistics(learning, owner, params);
                    }
                    if (isPendingConv) {
                        String convId = urlDecode(path.substring("/api/ai/conversations/".length()));
                        return handleConversationDetailLive(main, learning, owner, convId);
                    }
                    if ("GET".equals(method)) {
                        return handleLiveReadFallback(root, main, learning, owner, path, query);
                    }
                }
            }
        } catch (Throwable failure) {
            android.util.Log.w("NautilusFastApi", method + " " + path + " fallback (" + failure.getClass().getSimpleName() + ")");
        }
        return null;
    }

    // ------------------------------------------------------------------
    // Warm cache reader (matches backend/app/warm_projection.py stamps)
    // ------------------------------------------------------------------
    private ApiResponse readWarmCache(File root, File mainFile, File learningFile, String owner, String path, String query) {
        try {
            File cacheFile = child(root, "runtime/warm-cache.sqlite3");
            if (!cacheFile.isFile()) return null;
            String mainStamp = dbStamp(mainFile);
            String learningStamp = dbStamp(learningFile);
            String secretsSha = sha256File(child(root, "runtime/credentials/secrets.enc"));
            try (SQLiteDatabase cache = openReadOnly(cacheFile)) {
                Map<String, String> meta = new HashMap<>();
                try (Cursor c = cache.rawQuery("SELECT key, value FROM meta", null)) {
                    while (c.moveToNext()) meta.put(c.getString(0), c.getString(1));
                }
                if (!WARM_SCHEMA_VERSION.equals(meta.get("schema_version"))
                        || !owner.equals(meta.get("owner_id"))
                        || !mainStamp.equals(meta.get("main_stamp"))
                        || !learningStamp.equals(meta.get("learning_stamp"))
                        || !secretsSha.equals(meta.get("secrets_sha256"))) {
                    return null;
                }
                String key = canonicalCacheKey(path, query);
                try (Cursor c = cache.rawQuery(
                        "SELECT status, content_type, body FROM entries WHERE owner_id=? AND cache_key=?",
                        new String[]{owner, key})) {
                    if (c.moveToFirst()) {
                        int st = c.getInt(0);
                        String ct = c.getString(1);
                        String body = c.getString(2);
                        if (path.startsWith("/api/model-config/") && st == 200) {
                            JSONObject effective = new JSONObject(body).optJSONObject("effective");
                            if (effective == null || !effective.has("reasoning_default")
                                    || !effective.has("reasoning_default_configured")) return null;
                        }
                        return new ApiResponse(st, ct + "; charset=utf-8",
                            body.getBytes(StandardCharsets.UTF_8),
                            Collections.singletonMap("Cache-Control", "no-store"));
                    }
                }
            }
        } catch (Throwable ignored) {}
        return null;
    }

    static String dbStamp(File path) {
        String mainPart;
        if (!path.isFile()) return "missing";
        try {
            StructStat st = Os.stat(path.getPath());
            byte[] hdr = new byte[28];
            int read = 0;
            try (RandomAccessFile raf = new RandomAccessFile(path, "r")) {
                read = raf.read(hdr);
            }
            String chg = read >= 28 ? toHex(hdr, 24, 4) : "";
            mainPart = st.st_ino + ":" + st.st_size + ":" + chg;
        } catch (Throwable e) {
            return "missing";
        }
        File wal = new File(path.getPath() + "-wal");
        String walPart;
        if (wal.isFile()) {
            try {
                StructStat wst = Os.stat(wal.getPath());
                String wsalt = "";
                String wtail = "";
                try (RandomAccessFile raf = new RandomAccessFile(wal, "r")) {
                    byte[] whdr = new byte[24];
                    int r = raf.read(whdr);
                    if (r >= 24) wsalt = toHex(whdr, 16, 8);
                    int tailLen = (int) Math.min(16L, wst.st_size);
                    if (tailLen > 0) {
                        raf.seek(wst.st_size - tailLen);
                        byte[] tail = new byte[tailLen];
                        int tr = raf.read(tail);
                        if (tr > 0) wtail = toHex(tail, 0, tr);
                    }
                }
                walPart = wst.st_ino + ":" + wst.st_size + ":" + wsalt + ":" + wtail;
            } catch (Throwable e) {
                walPart = "none";
            }
        } else {
            walPart = "none";
        }
        return mainPart + "|" + walPart;
    }

    private static String canonicalCacheKey(String path, String query) {
        if (query == null || query.isEmpty()) return path;
        List<String[]> pairs = new ArrayList<>();
        for (String part : query.split("&")) {
            if (part.isEmpty()) continue;
            int eq = part.indexOf('=');
            String k = eq >= 0 ? urlDecode(part.substring(0, eq)) : urlDecode(part);
            String v = eq >= 0 ? urlDecode(part.substring(eq + 1)) : "";
            pairs.add(new String[]{k, v});
        }
        if (pairs.isEmpty()) return path;
        pairs.sort((a, b) -> {
            int c = a[0].compareTo(b[0]);
            return c != 0 ? c : a[1].compareTo(b[1]);
        });
        StringBuilder sb = new StringBuilder(path).append('?');
        for (int i = 0; i < pairs.size(); i++) {
            if (i > 0) sb.append('&');
            sb.append(queryEncode(pairs.get(i)[0])).append('=').append(queryEncode(pairs.get(i)[1]));
        }
        return sb.toString();
    }

    // ------------------------------------------------------------------
    // Live read fallbacks (when warm-cache is absent or invalidated)
    // ------------------------------------------------------------------
    private ApiResponse handleLiveReadFallback(File root, SQLiteDatabase main, SQLiteDatabase learning,
                                               String owner, String path, String query) throws Exception {
        File credDir = child(root, "runtime/credentials");
        Map<String, String> params = parseQuery(query);
        if ("/api/preferences".equals(path)) {
            return ApiResponse.json(200, readPreferencesLive(credDir, owner).toString());
        }
        if ("/api/learning/home/overview".equals(path)) {
            String tz = params.getOrDefault("timezone", ZoneId.systemDefault().getId());
            return ApiResponse.json(200, readHomeOverviewLive(main, learning, owner, tz).toString());
        }
        if ("/api/learning/home/conversations".equals(path)) {
            return ApiResponse.json(200, readHomeConversationsLive(main, learning, owner).toString());
        }
        if ("/api/learning/home/conversation-hub".equals(path)) {
            return ApiResponse.json(200, readConversationHubLive(main, learning, owner).toString());
        }
        if (path.startsWith("/api/learning/home/resume/")) {
            String cid = urlDecode(path.substring("/api/learning/home/resume/".length()));
            JSONObject resolved = resolveResumeLive(main, learning, owner, cid, true);
            return resolved == null ? ApiResponse.error(404, "原对话当前不可读取。") : ApiResponse.json(200, resolved.toString());
        }
        if ("/api/learning/coach".equals(path)) {
            return ApiResponse.json(200, readCoachViewMinimal(learning, owner).toString());
        }
        if ("/api/learning/coach/reminders".equals(path)) {
            return ApiResponse.json(200, "{\"items\":[]}");
        }
        if ("/api/learning/coach/conversations".equals(path)) {
            return ApiResponse.json(200, "{\"items\":[]}");
        }
        if ("/api/learning/state".equals(path)) {
            return ApiResponse.json(200, readLearningStateLive(learning, owner).toString());
        }
        if ("/api/learning/records".equals(path)) {
            return ApiResponse.json(200, readLearningRecordsLive(learning, owner).toString());
        }
        if ("/api/materials/library".equals(path)) {
            return ApiResponse.json(200, readMaterialsLibraryLive(learning, owner).toString());
        }
        if ("/api/ai/provider".equals(path)) {
            JSONObject pub = readDefaultProviderPublic(main, credDir, owner);
            return ApiResponse.json(200, new JSONObject().put("provider", pub == null ? JSONObject.NULL : pub).toString());
        }
        if ("/api/ai/providers".equals(path)) {
            return ApiResponse.json(200, readAllProvidersPublic(main, credDir, owner).toString());
        }
        if ("/api/ai/conversations".equals(path)) {
            return ApiResponse.json(200, readConversationsListLive(main, learning, owner).toString());
        }
        if (path.startsWith("/api/ai/conversations/")) {
            String rest = path.substring("/api/ai/conversations/".length());
            if (!rest.contains("/")) {
                return handleConversationDetailLive(main, learning, owner, urlDecode(rest));
            }
            if (rest.endsWith("/config")) {
                String cid = urlDecode(rest.substring(0, rest.length() - "/config".length()));
                return ApiResponse.json(200, new JSONObject().put("config", readConversationConfigLive(main, owner, cid)).toString());
            }
            if (rest.endsWith("/title-run")) {
                return ApiResponse.json(200, "{\"title_run\":null}");
            }
        }
        if (path.startsWith("/api/conversation-state/conversation/")) {
            String cid = urlDecode(path.substring("/api/conversation-state/conversation/".length()));
            return ApiResponse.json(200, readConversationStateLive(learning, owner, cid).toString());
        }
        if ("/api/ai/context".equals(path)) {
            return ApiResponse.json(200, "null");
        }
        if ("/api/diagnostics/settings".equals(path)) {
            File diagFile = child(root, "runtime/diagnostics/settings.json");
            if (diagFile.isFile()) {
                try {
                    JSONObject saved = new JSONObject(new String(Files.readAllBytes(diagFile.toPath()), StandardCharsets.UTF_8));
                    boolean enabled = saved.optBoolean(owner, false);
                    return ApiResponse.json(200, new JSONObject().put("enabled", enabled).put("max_bytes", 2097152).toString());
                } catch (Throwable ignored) {}
            }
            return ApiResponse.json(200, "{\"enabled\":false,\"max_bytes\":2097152}");
        }
        if ("/api/sync/status".equals(path)) {
            return ApiResponse.json(200, "{\"enabled\":false,\"complete_sync_supported\":false,\"peers\":[]}");
        }
        if ("/api/sync/conflicts".equals(path)) {
            return ApiResponse.json(200, "{\"enabled\":false,\"items\":[]}");
        }
        return null;
    }

    // ------------------------------------------------------------------
    // Study clock & statistics (live SQLite matching study_clock.py)
    // ------------------------------------------------------------------
    private JSONObject readStudyClock(SQLiteDatabase learning, String owner) throws Exception {
        Instant now = Instant.now();
        long revision = 0;
        try (Cursor c = learning.rawQuery("SELECT revision FROM study_clock WHERE owner_id=?", new String[]{owner})) {
            if (c.moveToFirst()) revision = c.getLong(0);
        }
        JSONObject period = null;
        try (Cursor c = learning.rawQuery(
                "SELECT id, owner_id, status, started_at, finished_at, execution_device_id FROM study_clock_period "
                        + "WHERE owner_id=? AND execution_device_id='' AND status!='finished' LIMIT 1",
                new String[]{owner})) {
            if (c.moveToFirst()) {
                String pid = c.getString(0);
                String st = c.getString(2);
                double secs = 0.0;
                try (Cursor ic = learning.rawQuery(
                        "SELECT started_at, ended_at FROM study_clock_interval WHERE period_id=? ORDER BY started_at",
                        new String[]{pid})) {
                    while (ic.moveToNext()) {
                        Instant s = parseInstant(ic.getString(0));
                        Instant e = ic.isNull(1) ? now : parseInstant(ic.getString(1));
                        if (e.isAfter(s)) secs += (e.toEpochMilli() - s.toEpochMilli()) / 1000.0;
                    }
                }
                Long duration = null;
                try (Cursor dc = learning.rawQuery(
                        "SELECT duration_seconds FROM study_countdown WHERE period_id=?", new String[]{pid})) {
                    if (dc.moveToFirst() && !dc.isNull(0)) duration = dc.getLong(0);
                }
                String deadlineAt = null;
                if (duration != null && "running".equals(st)) {
                    long remMs = Math.max(0L, Math.round((duration - secs) * 1000.0));
                    deadlineAt = now.plusMillis(remMs).toString();
                }
                period = new JSONObject()
                    .put("id", pid)
                    .put("owner_id", c.getString(1))
                    .put("status", st)
                    .put("started_at", c.getString(3))
                    .put("finished_at", c.isNull(4) ? JSONObject.NULL : c.getString(4))
                    .put("execution_device_id", c.getString(5))
                    .put("seconds", secs)
                    .put("duration_seconds", duration == null ? JSONObject.NULL : duration)
                    .put("deadline_at", deadlineAt == null ? JSONObject.NULL : deadlineAt);
            }
        }
        JSONObject completed = null;
        try (Cursor c = learning.rawQuery(
                "SELECT c.period_id, c.completed_at FROM study_countdown c "
                        + "JOIN study_clock_period p ON p.id=c.period_id WHERE p.owner_id=? AND p.execution_device_id='' "
                        + "AND c.completed_at IS NOT NULL ORDER BY c.completed_at DESC LIMIT 1",
                new String[]{owner})) {
            if (c.moveToFirst()) {
                completed = new JSONObject()
                    .put("period_id", c.getString(0))
                    .put("completed_at", c.getString(1));
            }
        }
        return new JSONObject()
            .put("revision", revision)
            .put("period", period == null ? JSONObject.NULL : period)
            .put("server_now", now.toString())
            .put("completed", completed == null ? JSONObject.NULL : completed);
    }

    private ApiResponse handleStatistics(SQLiteDatabase learning, String owner, Map<String, String> params) throws Exception {
        String kind = params.getOrDefault("kind", "week");
        String tzName = params.getOrDefault("timezone", "UTC");
        String anchorStr = params.get("anchor");
        if (anchorStr == null || anchorStr.isEmpty()) {
            return ApiResponse.error(422, "缺少日期参数。");
        }
        ZoneId tz;
        try { tz = ZoneId.of(tzName); }
        catch (Exception e) { return ApiResponse.error(422, "请选择有效时区。"); }
        LocalDate anchor = LocalDate.parse(anchorStr);
        LocalDate first, last;
        int count;
        if ("range".equals(kind)) {
            String endStr = params.get("end");
            if (endStr == null) return ApiResponse.error(422, "请选择有效的起止日期。");
            LocalDate end = LocalDate.parse(endStr);
            if (end.isBefore(anchor)) return ApiResponse.error(422, "请选择有效的起止日期。");
            first = anchor;
            last = end.plusDays(1);
            count = (int) ChronoUnit.DAYS.between(first, last);
        } else if ("week".equals(kind)) {
            first = anchor.minusDays(anchor.getDayOfWeek().getValue() - 1L);
            last = first.plusDays(7);
            count = 42;
        } else if ("month".equals(kind)) {
            first = anchor.withDayOfMonth(1);
            last = first.plusMonths(1);
            count = (int) ChronoUnit.DAYS.between(first, last);
        } else if ("year".equals(kind)) {
            first = LocalDate.of(anchor.getYear(), 1, 1);
            last = LocalDate.of(anchor.getYear() + 1, 1, 1);
            count = 12;
        } else {
            first = anchor;
            last = first.plusDays(1);
            count = 24;
        }
        Instant low = first.atStartOfDay(tz).toInstant();
        Instant high = last.atStartOfDay(tz).toInstant();
        List<Instant[]> rawIntervals = new ArrayList<>();
        try (Cursor rows = learning.rawQuery(
                "SELECT i.started_at, i.ended_at FROM study_clock_interval i "
                        + "JOIN study_clock_period p ON p.id=i.period_id "
                        + "WHERE p.owner_id=? AND p.status='finished' AND i.ended_at>? AND i.started_at<? ORDER BY i.started_at",
                new String[]{owner, low.toString(), high.toString()})) {
            while (rows.moveToNext()) {
                Instant s = parseInstant(rows.getString(0));
                Instant e = parseInstant(rows.getString(1));
                if (s.isBefore(low)) s = low;
                if (e.isAfter(high)) e = high;
                if (e.isAfter(s)) rawIntervals.add(new Instant[]{s, e});
            }
        }
        rawIntervals.sort(Comparator.comparing(a -> a[0]));
        List<Instant[]> merged = new ArrayList<>();
        for (Instant[] iv : rawIntervals) {
            if (!merged.isEmpty() && !iv[0].isAfter(merged.get(merged.size() - 1)[1])) {
                Instant[] prev = merged.get(merged.size() - 1);
                if (iv[1].isAfter(prev[1])) prev[1] = iv[1];
            } else {
                merged.add(new Instant[]{iv[0], iv[1]});
            }
        }

        double[] binSeconds = new double[count];
        JSONArray[] binSegments = new JSONArray[count];
        for (int i = 0; i < count; i++) binSegments[i] = new JSONArray();
        Set<LocalDate> studyDays = new HashSet<>();

        for (Instant[] iv : merged) {
            Instant cur = iv[0];
            while (cur.isBefore(iv[1])) {
                ZonedDateTime zCur = cur.atZone(tz);
                ZonedDateTime nextBoundary;
                if ("day".equals(kind)) {
                    nextBoundary = zCur.truncatedTo(ChronoUnit.HOURS).plusHours(1);
                } else if ("week".equals(kind)) {
                    int nextSlot = ((zCur.getHour() / 4) + 1) * 4;
                    nextBoundary = nextSlot >= 24
                        ? zCur.toLocalDate().plusDays(1).atStartOfDay(tz)
                        : zCur.toLocalDate().atTime(nextSlot, 0).atZone(tz);
                } else if ("year".equals(kind)) {
                    nextBoundary = zCur.toLocalDate().withDayOfMonth(1).plusMonths(1).atStartOfDay(tz);
                } else {
                    nextBoundary = zCur.toLocalDate().plusDays(1).atStartOfDay(tz);
                }
                Instant stepEnd = nextBoundary.toInstant();
                if (!stepEnd.isAfter(cur)) stepEnd = cur.plusSeconds(3600);
                if (stepEnd.isAfter(iv[1])) stepEnd = iv[1];
                Instant mid = Instant.ofEpochMilli((cur.toEpochMilli() + stepEnd.toEpochMilli()) / 2L);
                ZonedDateTime local = mid.atZone(tz);
                int idx;
                if ("day".equals(kind)) idx = local.getHour();
                else if ("week".equals(kind)) idx = (int) ChronoUnit.DAYS.between(first, local.toLocalDate()) * 6 + local.getHour() / 4;
                else if ("year".equals(kind)) idx = local.getMonthValue() - 1;
                else idx = (int) ChronoUnit.DAYS.between(first, local.toLocalDate());
                if (idx >= 0 && idx < count) {
                    double sec = (stepEnd.toEpochMilli() - cur.toEpochMilli()) / 1000.0;
                    binSeconds[idx] += sec;
                    binSegments[idx].put(new JSONObject()
                        .put("start", DateTimeFormatter.ISO_OFFSET_DATE_TIME.format(cur.atZone(tz)))
                        .put("end", DateTimeFormatter.ISO_OFFSET_DATE_TIME.format(stepEnd.atZone(tz)))
                        .put("seconds", sec));
                    studyDays.add(local.toLocalDate());
                }
                cur = stepEnd;
            }
        }
        JSONArray binsJson = new JSONArray();
        double totalSeconds = 0.0;
        for (int i = 0; i < count; i++) {
            totalSeconds += binSeconds[i];
            binsJson.put(new JSONObject().put("seconds", binSeconds[i]).put("segments", binSegments[i]));
        }
        JSONObject out = new JSONObject()
            .put("kind", kind)
            .put("first", first.toString())
            .put("last", last.toString())
            .put("timezone", tzName)
            .put("span_seconds", (high.toEpochMilli() - low.toEpochMilli()) / 1000.0)
            .put("seconds", totalSeconds)
            .put("days", studyDays.size())
            .put("bins", binsJson);
        return ApiResponse.json(200, out.toString());
    }

    // ------------------------------------------------------------------
    // Home overview, conversations, resume, learning state/records/library
    // ------------------------------------------------------------------
    private JSONObject readPreferencesLive(File credDir, String owner) throws Exception {
        JSONObject def = new JSONObject()
            .put("conflict_policy", "ask")
            .put("search", new JSONObject().put("mode", "off"))
            .put("teaching_mode", "stepwise")
            .put("teacher_display_name", "老师")
            .put("statistics_timezone", JSONObject.NULL)
            .put("show_answer_metrics", false)
            .put("suggestion_model", JSONObject.NULL)
            .put("title_model", JSONObject.NULL);
        String raw = readFernetValue(credDir, "learning-preferences:" + owner);
        if (raw == null || raw.isEmpty()) return def;
        try {
            JSONObject saved = new JSONObject(raw);
            for (String k : new String[]{"conflict_policy", "teaching_mode", "teacher_display_name", "statistics_timezone",
                    "show_answer_metrics", "suggestion_model", "title_model", "search"}) {
                if (saved.has(k)) def.put(k, saved.get(k));
            }
            if (def.optString("teacher_display_name", "").trim().isEmpty()) {
                def.put("teacher_display_name", "老师");
            }
        } catch (Throwable ignored) {}
        return def;
    }

    private JSONObject readHomeOverviewLive(SQLiteDatabase main, SQLiteDatabase learning, String owner, String tzName) throws Exception {
        ZoneId tz;
        try { tz = ZoneId.of(tzName); } catch (Exception e) { tz = ZoneId.systemDefault(); }
        Instant now = Instant.now();
        LocalDate today = now.atZone(tz).toLocalDate();
        List<JSONObject> arranged = new ArrayList<>();
        try (Cursor plans = learning.rawQuery(
                "SELECT p.id, p.title, v.data_json FROM learning_plan p "
                        + "JOIN learning_plan_commitment_state s ON s.owner_id=p.owner_id AND s.plan_id=p.id "
                        + "JOIN learning_commitment_version v ON v.owner_id=p.owner_id AND v.plan_id=p.id AND v.id=s.current_version_id "
                        + "LEFT JOIN learning_goal g ON g.owner_id=p.owner_id AND g.id=p.goal_id "
                        + "LEFT JOIN learning_plan_path_state r ON r.owner_id=p.owner_id AND r.plan_id=p.id "
                        + "WHERE p.owner_id=? AND p.status='active' AND (g.status IS NULL OR g.status IN ('active','hypothesis')) "
                        + "AND COALESCE(r.status,'active')='active'",
                new String[]{owner})) {
            while (plans.moveToNext()) {
                String planId = plans.getString(0);
                String planTitle = plans.getString(1);
                JSONArray items = new JSONArray(plans.getString(2));
                for (int i = 0; i < items.length(); i++) {
                    JSONObject item = items.getJSONObject(i);
                    String itemId = item.getString("id");
                    String actionId = item.getString("action_id");
                    String dueAt = item.isNull("due_at") ? null : item.optString("due_at", null);
                    String st = "planned";
                    try (Cursor ic = learning.rawQuery(
                            "SELECT i.future_due_at, i.status, a.title, a.status, d.status FROM learning_action a "
                                    + "LEFT JOIN learning_commitment_item i ON i.owner_id=a.owner_id AND i.id=? "
                                    + "LEFT JOIN learning_delegation d ON d.owner_id=i.owner_id AND d.id=i.delegation_id "
                                    + "WHERE a.owner_id=? AND a.id=? AND a.status!='cancelled'",
                            new String[]{itemId, owner, actionId})) {
                        if (!ic.moveToFirst()) continue;
                        if (!ic.isNull(1)) {
                            dueAt = ic.isNull(0) ? null : ic.getString(0);
                            String aStat = ic.getString(3), dStat = ic.isNull(4) ? null : ic.getString(4);
                            st = ("completed".equals(aStat) || "completed".equals(dStat)) ? "completed" : ic.getString(1);
                        }
                        if (dueAt == null || dueAt.isEmpty() || "skipped".equals(st) || "deferred".equals(st)) continue;
                        arranged.add(new JSONObject()
                            .put("id", itemId)
                            .put("kind", "task")
                            .put("title", ic.getString(2))
                            .put("plan_id", planId)
                            .put("plan_title", planTitle)
                            .put("action_id", actionId)
                            .put("due_at", dueAt)
                            .put("status", st)
                            .put("estimate_min", item.isNull("estimate_min_minutes") ? JSONObject.NULL : item.opt("estimate_min_minutes"))
                            .put("estimate_max", item.isNull("estimate_max_minutes") ? JSONObject.NULL : item.opt("estimate_max_minutes")));
                    }
                }
            }
        }
        arranged.sort((a, b) -> {
            int c = parseInstant(a.optString("due_at")).compareTo(parseInstant(b.optString("due_at")));
            return c != 0 ? c : a.optString("id").compareTo(b.optString("id"));
        });
        JSONArray current = new JSONArray(), overdue = new JSONArray();
        for (JSONObject row : arranged) {
            LocalDate d = parseInstant(row.getString("due_at")).atZone(tz).toLocalDate();
            if (d.equals(today)) current.put(row);
            else if (d.isBefore(today) && !"completed".equals(row.getString("status"))) overdue.put(row);
        }
        JSONObject recent = null;
        try (Cursor chats = main.rawQuery(
                "SELECT id, title FROM conversation WHERE identity_id=? AND deleted_at IS NULL "
                        + "AND context_scope='independent' AND status='active' AND last_message_at IS NOT NULL "
                        + "ORDER BY last_message_at DESC, rowid DESC LIMIT 10",
                new String[]{owner})) {
            while (chats.moveToNext()) {
                String cid = chats.getString(0);
                if (exists(learning, "SELECT 1 FROM learning_coach_conversation WHERE owner_id=? AND conversation_id=?", owner, cid)) continue;
                JSONObject candidate = resolveResumeLive(main, learning, owner, cid, true);
                if (candidate != null) {
                    recent = candidate;
                    break;
                }
            }
        }
        return new JSONObject()
            .put("today", today.toString())
            .put("items", current)
            .put("overdue", overdue)
            .put("resume", recent == null ? JSONObject.NULL : recent);
    }

    private JSONObject readHomeConversationsLive(SQLiteDatabase main, SQLiteDatabase learning, String owner) throws Exception {
        Set<String> linked = new HashSet<>();
        try (Cursor c = learning.rawQuery("SELECT conversation_id FROM learning_room_conversation WHERE owner_id=?", new String[]{owner})) {
            while (c.moveToNext()) linked.add(c.getString(0));
        }
        Set<String> coaches = new HashSet<>();
        try (Cursor c = learning.rawQuery("SELECT conversation_id FROM learning_coach_conversation WHERE owner_id=?", new String[]{owner})) {
            while (c.moveToNext()) coaches.add(c.getString(0));
        }
        List<JSONObject> items = new ArrayList<>();
        try (Cursor c = main.rawQuery(
                "SELECT id, title, context_scope, status, last_message_at, created_at FROM conversation "
                        + "WHERE identity_id=? AND deleted_at IS NULL ORDER BY COALESCE(last_message_at, created_at) DESC, rowid DESC",
                new String[]{owner})) {
            while (c.moveToNext()) {
                String id = c.getString(0);
                String scope = c.getString(2);
                String kind = coaches.contains(id) ? "coach"
                    : (linked.contains(id) || "task".equals(scope)) ? "task" : "independent";
                String lastAt = c.isNull(4) ? c.getString(5) : c.getString(4);
                items.add(new JSONObject()
                    .put("id", id)
                    .put("title", c.getString(1))
                    .put("kind", kind)
                    .put("status", c.getString(3))
                    .put("last_at", lastAt));
            }
        }
        try (Cursor c = learning.rawQuery(
                "SELECT d.id, d.title, d.created_at, MAX(COALESCE(t.finished_at, t.created_at)) AS last_at "
                        + "FROM learning_question_discussion d LEFT JOIN learning_discussion_turn t ON t.discussion_id=d.id AND t.status!='purged' "
                        + "WHERE d.owner_id=? AND d.purged_at IS NULL GROUP BY d.id",
                new String[]{owner})) {
            while (c.moveToNext()) {
                String title = c.isNull(1) || c.getString(1).isEmpty() ? "题目讨论" : c.getString(1);
                String lastAt = c.isNull(3) ? c.getString(2) : c.getString(3);
                items.add(new JSONObject()
                    .put("id", c.getString(0))
                    .put("title", title)
                    .put("kind", "discussion")
                    .put("status", "active")
                    .put("last_at", lastAt));
            }
        }
        items.sort((a, b) -> {
            int cmp = parseInstant(b.optString("last_at")).compareTo(parseInstant(a.optString("last_at")));
            return cmp != 0 ? cmp : b.optString("id").compareTo(a.optString("id"));
        });
        JSONArray arr = new JSONArray();
        for (JSONObject item : items) arr.put(item);
        return new JSONObject().put("items", arr);
    }

    private JSONObject readConversationHubLive(SQLiteDatabase main, SQLiteDatabase learning, String owner) throws Exception {
        Map<String, JSONObject> meta = new HashMap<>();
        try (Cursor c = learning.rawQuery(
                "SELECT source, item_id, category_id, pinned, rank, archived, trashed, purged_at FROM learning_hub_item WHERE owner_id=?",
                new String[]{owner})) {
            while (c.moveToNext()) {
                JSONObject row = new JSONObject()
                    .put("category_id", c.isNull(2) ? JSONObject.NULL : c.getString(2))
                    .put("pinned", c.getInt(3) != 0)
                    .put("rank", c.isNull(4) ? JSONObject.NULL : c.getInt(4))
                    .put("archived", c.getInt(5) != 0)
                    .put("trashed", c.getInt(6) != 0)
                    .put("purged", !c.isNull(7));
                meta.put(c.getString(0) + ":" + c.getString(1), row);
            }
        } catch (Throwable ignored) {}
        Map<String, Boolean> coachPurged = new HashMap<>();
        try (Cursor c = learning.rawQuery(
                "SELECT conversation_id, purged_at FROM learning_coach_conversation WHERE owner_id=?",
                new String[]{owner})) {
            while (c.moveToNext()) coachPurged.put(c.getString(0), !c.isNull(1));
        } catch (Throwable ignored) {}
        Set<String> tasks = new HashSet<>();
        try (Cursor c = learning.rawQuery(
                "SELECT conversation_id FROM learning_room_conversation WHERE owner_id=?",
                new String[]{owner})) {
            while (c.moveToNext()) tasks.add(c.getString(0));
        } catch (Throwable ignored) {}

        JSONArray items = new JSONArray();
        try (Cursor c = main.rawQuery(
                "SELECT id, title, context_scope, status, last_message_at, created_at, deleted_at FROM conversation "
                        + "WHERE identity_id=? ORDER BY rowid DESC",
                new String[]{owner})) {
            while (c.moveToNext()) {
                String id = c.getString(0);
                JSONObject itemMeta = meta.get("conversation:" + id);
                if (Boolean.TRUE.equals(coachPurged.get(id)) || (itemMeta != null && itemMeta.optBoolean("purged"))) continue;
                String scope = c.getString(2);
                String kind = coachPurged.containsKey(id) ? "coach"
                    : (tasks.contains(id) || "task".equals(scope)) ? "task"
                    : "plan".equals(scope) ? "plan" : "independent";
                boolean archived = "archived".equals(c.getString(3));
                boolean trashed = !c.isNull(6);
                String createdAt = c.getString(5);
                String lastAt = c.isNull(4) ? createdAt : c.getString(4);
                items.put(new JSONObject()
                    .put("id", id)
                    .put("source", "conversation")
                    .put("kind", kind)
                    .put("title", c.getString(1))
                    .put("status", archived ? "archived" : "active")
                    .put("collection", trashed ? "trash" : archived ? "archive" : "inbox")
                    .put("created_at", createdAt)
                    .put("last_at", lastAt)
                    .put("category_id", itemMeta != null ? itemMeta.opt("category_id") : JSONObject.NULL)
                    .put("pinned", itemMeta != null && itemMeta.optBoolean("pinned"))
                    .put("rank", itemMeta != null ? itemMeta.opt("rank") : JSONObject.NULL));
            }
        }
        try (Cursor c = learning.rawQuery(
                "SELECT d.id, d.title, d.created_at, MAX(COALESCE(t.finished_at, t.created_at)) AS last_at "
                        + "FROM learning_question_discussion d LEFT JOIN learning_discussion_turn t ON t.discussion_id=d.id AND t.status!='purged' "
                        + "WHERE d.owner_id=? AND d.purged_at IS NULL GROUP BY d.id",
                new String[]{owner})) {
            while (c.moveToNext()) {
                String id = c.getString(0);
                JSONObject itemMeta = meta.get("discussion:" + id);
                if (itemMeta != null && itemMeta.optBoolean("purged")) continue;
                String title = c.isNull(1) || c.getString(1).isEmpty() ? "题目讨论" : c.getString(1);
                String createdAt = c.getString(2);
                String lastAt = c.isNull(3) ? createdAt : c.getString(3);
                boolean archived = itemMeta != null && itemMeta.optBoolean("archived");
                boolean trashed = itemMeta != null && itemMeta.optBoolean("trashed");
                items.put(new JSONObject()
                    .put("id", id)
                    .put("source", "discussion")
                    .put("kind", "discussion")
                    .put("title", title)
                    .put("status", archived ? "archived" : "active")
                    .put("collection", trashed ? "trash" : archived ? "archive" : "inbox")
                    .put("created_at", createdAt)
                    .put("last_at", lastAt)
                    .put("category_id", itemMeta != null ? itemMeta.opt("category_id") : JSONObject.NULL)
                    .put("pinned", itemMeta != null && itemMeta.optBoolean("pinned"))
                    .put("rank", itemMeta != null ? itemMeta.opt("rank") : JSONObject.NULL));
            }
        } catch (Throwable ignored) {}

        JSONArray categories = new JSONArray();
        try (Cursor c = learning.rawQuery(
                "SELECT id, name FROM learning_hub_category WHERE owner_id=? ORDER BY rowid",
                new String[]{owner})) {
            while (c.moveToNext()) {
                categories.put(new JSONObject().put("id", c.getString(0)).put("name", c.getString(1)));
            }
        } catch (Throwable ignored) {}

        Object filtersObj = JSONObject.NULL;
        try (Cursor c = learning.rawQuery(
                "SELECT selection FROM learning_hub_filter WHERE owner_id=?",
                new String[]{owner})) {
            if (c.moveToFirst() && !c.isNull(0)) {
                JSONObject f = new JSONObject(c.getString(0));
                f.remove("categories_initialized");
                if (f.length() > 0) filtersObj = f;
            }
        } catch (Throwable ignored) {}

        return new JSONObject()
            .put("items", items)
            .put("categories", categories)
            .put("filters", filtersObj);
    }

    private JSONObject resolveResumeLive(SQLiteDatabase main, SQLiteDatabase learning, String owner, String cid, boolean preview) throws Exception {
        String title, scope;
        try (Cursor c = main.rawQuery(
                "SELECT title, context_scope FROM conversation WHERE id=? AND identity_id=? AND deleted_at IS NULL",
                new String[]{cid, owner})) {
            if (!c.moveToFirst()) return null;
            title = c.getString(0);
            scope = c.getString(1);
        }
        String targetId = null;
        if ("task".equals(scope) || "plan".equals(scope)) {
            targetId = scalar(main, "SELECT target_id FROM conversation_link WHERE conversation_id=? AND link_role='primary' LIMIT 1", cid);
        }
        JSONObject state = readConversationStateLive(learning, owner, cid);
        JSONObject previewObj = null;
        if (preview) {
            try (Cursor c = main.rawQuery(
                    "SELECT id, content FROM message WHERE conversation_id=? AND role='assistant' AND status='complete' AND content!='' ORDER BY sequence DESC LIMIT 1",
                    new String[]{cid})) {
                if (c.moveToFirst()) {
                    previewObj = new JSONObject().put("message_id", c.getString(0)).put("content", c.getString(1));
                }
            }
        }
        JSONObject anchor = new JSONObject()
            .put("conversation_id", cid)
            .put("leaf_id", state.opt("leaf_id"))
            .put("paths", state.optJSONObject("paths"));
        return new JSONObject()
            .put("conversation_id", cid)
            .put("title", title)
            .put("scope", scope)
            .put("target_id", targetId == null ? JSONObject.NULL : targetId)
            .put("brief", JSONObject.NULL)
            .put("anchor", anchor)
            .put("preview", previewObj == null ? JSONObject.NULL : previewObj);
    }

    private JSONObject readCoachViewMinimal(SQLiteDatabase learning, String owner) throws Exception {
        JSONObject settings = new JSONObject()
            .put("revision", 0)
            .put("enabled", false)
            .put("timezone", "Asia/Shanghai")
            .put("max_calls_per_session", 2)
            .put("max_calls_per_day", 5)
            .put("cooldown_minutes", 30);
        try (Cursor c = learning.rawQuery(
                "SELECT revision, enabled, timezone, max_calls_per_session, max_calls_per_day, cooldown_minutes "
                        + "FROM learning_coach_settings WHERE owner_id=? LIMIT 1",
                new String[]{owner})) {
            if (c.moveToFirst()) {
                settings.put("revision", c.getInt(0))
                    .put("enabled", c.getInt(1) != 0)
                    .put("timezone", c.getString(2))
                    .put("max_calls_per_session", c.getInt(3))
                    .put("max_calls_per_day", c.getInt(4))
                    .put("cooldown_minutes", c.getInt(5));
            }
        } catch (Throwable ignored) {}
        return new JSONObject()
            .put("settings", settings)
            .put("candidates", new JSONArray())
            .put("latest_run", JSONObject.NULL)
            .put("active_run", JSONObject.NULL)
            .put("gate", JSONObject.NULL);
    }

    private JSONObject readLearningStateLive(SQLiteDatabase learning, String owner) throws Exception {
        JSONObject out = new JSONObject();
        out.put("goals", queryRowsJson(learning, "SELECT * FROM learning_goal WHERE owner_id=? ORDER BY created_at DESC", owner));
        out.put("plans", queryRowsJson(learning, "SELECT * FROM learning_plan WHERE owner_id=? ORDER BY created_at DESC", owner));
        out.put("actions", queryRowsJson(learning, "SELECT * FROM learning_action WHERE owner_id=? ORDER BY created_at ASC", owner));
        out.put("action_links", queryRowsJson(learning, "SELECT * FROM learning_action_link WHERE owner_id=?", owner));
        out.put("outcomes", queryRowsJson(learning, "SELECT * FROM learning_outcome WHERE owner_id=? ORDER BY created_at DESC", owner));
        out.put("delegations", queryRowsJson(learning, "SELECT * FROM learning_delegation WHERE owner_id=? ORDER BY rowid DESC", owner));
        out.put("sessions", queryRowsJson(learning, "SELECT * FROM learning_session WHERE owner_id=? ORDER BY rowid DESC", owner));
        return out;
    }

    private JSONArray readLearningRecordsLive(SQLiteDatabase learning, String owner) throws Exception {
        return queryRowsJson(learning,
            "SELECT d.id, d.status, d.action_id, d.outcome_id, a.title, "
                    + "COALESCE(g.title,'') AS goal_title, COALESCE(p.title,'') AS plan_title, d.created_at, "
                    + "(SELECT id FROM learning_session s WHERE s.owner_id=d.owner_id AND s.delegation_id=d.id ORDER BY s.rowid DESC LIMIT 1) AS session_id, "
                    + "(SELECT COUNT(*) FROM learning_verification v WHERE v.owner_id=d.owner_id AND v.delegation_id=d.id) AS verification_count "
                    + "FROM learning_delegation d JOIN learning_action a ON a.owner_id=d.owner_id AND a.id=d.action_id "
                    + "LEFT JOIN learning_action_link l ON l.owner_id=d.owner_id AND l.action_id=d.action_id "
                    + "LEFT JOIN learning_plan p ON p.owner_id=l.owner_id AND p.id=l.plan_id "
                    + "LEFT JOIN learning_goal g ON g.owner_id=p.owner_id AND g.id=p.goal_id "
                    + "WHERE d.owner_id=? ORDER BY d.rowid DESC",
            owner);
    }

    private JSONObject readMaterialsLibraryLive(SQLiteDatabase learning, String owner) throws Exception {
        JSONArray versions = queryRowsJson(learning,
            "SELECT m.* FROM learning_task_material m "
                    + "JOIN learning_material_library l ON l.owner_id=m.owner_id AND l.material_id=m.material_id "
                    + "WHERE m.owner_id=? AND l.removed_at IS NULL AND m.purged_at IS NULL ORDER BY l.created_at DESC, m.version DESC",
            owner);
        return new JSONObject().put("versions", versions);
    }

    private JSONObject readConversationStateLive(SQLiteDatabase learning, String owner, String cid) throws Exception {
        try (Cursor c = learning.rawQuery(
                "SELECT revision, leaf_id, paths_json, source_scope_json, search_override_json "
                        + "FROM learning_conversation_state WHERE owner_id=? AND scope_kind='conversation' AND scope_id=?",
                new String[]{owner, cid})) {
            if (c.moveToFirst()) {
                return new JSONObject()
                    .put("scope_kind", "conversation")
                    .put("scope_id", cid)
                    .put("revision", c.getInt(0))
                    .put("leaf_id", c.isNull(1) ? JSONObject.NULL : c.getString(1))
                    .put("paths", new JSONObject(c.isNull(2) ? "{}" : c.getString(2)))
                    .put("source_scope", new JSONObject(c.isNull(3) ? "{\"mode\":\"unspecified\",\"version_ids\":[]}" : c.getString(3)))
                    .put("search_override", c.isNull(4) ? JSONObject.NULL : new JSONObject(c.getString(4)))
                    .put("issues", new JSONArray());
            }
        } catch (Throwable ignored) {}
        return new JSONObject()
            .put("scope_kind", "conversation")
            .put("scope_id", cid)
            .put("revision", 0)
            .put("leaf_id", JSONObject.NULL)
            .put("paths", new JSONObject())
            .put("source_scope", new JSONObject().put("mode", "unspecified").put("version_ids", new JSONArray()))
            .put("search_override", JSONObject.NULL)
            .put("issues", new JSONArray());
    }

    // ------------------------------------------------------------------
    // Providers & Conversations live readers
    // ------------------------------------------------------------------
    private JSONObject readDefaultProviderPublic(SQLiteDatabase main, File credDir, String owner) throws Exception {
        try (Cursor c = main.rawQuery(
                "SELECT * FROM provider_profile WHERE identity_id=? AND deleted_at IS NULL ORDER BY is_default DESC, created_at ASC LIMIT 1",
                new String[]{owner})) {
            if (!c.moveToFirst()) return null;
            return providerRowToPublic(main, credDir, rowToMap(c), false);
        }
    }

    private JSONArray readAllProvidersPublic(SQLiteDatabase main, File credDir, String owner) throws Exception {
        JSONArray out = new JSONArray();
        try (Cursor c = main.rawQuery(
                "SELECT * FROM provider_profile WHERE identity_id=? AND deleted_at IS NULL ORDER BY is_default DESC, created_at ASC",
                new String[]{owner})) {
            while (c.moveToNext()) {
                out.put(providerRowToPublic(main, credDir, rowToMap(c), true));
            }
        }
        return out;
    }

    private JSONObject providerRowToPublic(SQLiteDatabase main, File credDir, Map<String, Object> profile, boolean includeModels) throws Exception {
        String id = String.valueOf(profile.get("id"));
        String credKey = String.valueOf(profile.get("credential_key"));
        String secret = readFernetValue(credDir, credKey);
        boolean hasKey = secret != null && !secret.isEmpty();
        String apiProtocol = resolveProtocol(credDir, id, String.valueOf(profile.get("base_url")));
        String defModelId = profile.get("default_model_id") == null ? null : String.valueOf(profile.get("default_model_id"));
        JSONObject defModel = null;
        if (defModelId != null) {
            try (Cursor mc = main.rawQuery("SELECT * FROM provider_model WHERE id=? AND provider_profile_id=?", new String[]{defModelId, id})) {
                if (mc.moveToFirst()) defModel = modelRowToPublic(rowToMap(mc));
            }
        }
        JSONObject obj = new JSONObject()
            .put("id", id)
            .put("display_name", profile.get("display_name"))
            .put("provider_kind", profile.get("provider_kind"))
            .put("api_protocol", apiProtocol)
            .put("base_url", profile.get("base_url"))
            .put("model", profile.get("model"))
            .put("enabled", asInt(profile.get("enabled")) != 0)
            .put("is_default", asInt(profile.get("is_default")) != 0)
            .put("config_version", asInt(profile.get("config_version")))
            .put("credential_version", asInt(profile.get("credential_version")))
            .put("request_timeout_seconds", asInt(profile.get("request_timeout_seconds")))
            .put("has_api_key", hasKey)
            .put("api_key_masked", hasKey ? FernetStore.maskSecret(secret) : "")
            .put("credential_error", JSONObject.NULL)
            .put("last_test_status", profile.get("last_test_status") == null ? JSONObject.NULL : profile.get("last_test_status"))
            .put("last_test_error", profile.get("last_test_error") == null ? JSONObject.NULL : profile.get("last_test_error"))
            .put("last_tested_at", profile.get("last_tested_at") == null ? JSONObject.NULL : profile.get("last_tested_at"))
            .put("updated_at", profile.get("updated_at"))
            .put("default_model_id", defModelId == null ? JSONObject.NULL : defModelId)
            .put("default_model", defModel == null ? JSONObject.NULL : defModel);
        if (includeModels) {
            JSONArray models = new JSONArray();
            try (Cursor mc = main.rawQuery(
                    "SELECT * FROM provider_model WHERE provider_profile_id=? ORDER BY enabled DESC, display_name COLLATE NOCASE, model_id",
                    new String[]{id})) {
                while (mc.moveToNext()) models.put(modelRowToPublic(rowToMap(mc)));
            }
            obj.put("models", models);
        }
        return obj;
    }

    private JSONObject modelRowToPublic(Map<String, Object> m) throws Exception {
        return new JSONObject()
            .put("id", m.get("id"))
            .put("provider_profile_id", m.get("provider_profile_id"))
            .put("model_id", m.get("model_id"))
            .put("display_name", m.get("display_name"))
            .put("source", m.get("source"))
            .put("enabled", asInt(m.get("enabled")) != 0)
            .put("discovery_status", m.get("discovery_status"))
            .put("last_discovered_at", m.get("last_discovered_at") == null ? JSONObject.NULL : m.get("last_discovered_at"))
            .put("capabilities", new JSONObject(m.get("capabilities_json") == null ? "{}" : String.valueOf(m.get("capabilities_json"))))
            .put("capability_source", m.get("capability_source"))
            .put("overrides", new JSONObject(m.get("overrides_json") == null ? "{}" : String.valueOf(m.get("overrides_json"))));
    }

    private JSONArray readConversationsListLive(SQLiteDatabase main, SQLiteDatabase learning, String owner) throws Exception {
        Set<String> coaches = new HashSet<>();
        try (Cursor c = learning.rawQuery("SELECT conversation_id FROM learning_coach_conversation WHERE owner_id=?", new String[]{owner})) {
            while (c.moveToNext()) coaches.add(c.getString(0));
        }
        JSONArray arr = queryRowsJson(main,
            "SELECT c.*, l.target_type AS link_type, l.target_id AS link_target_id FROM conversation c "
                    + "LEFT JOIN conversation_link l ON l.conversation_id=c.id AND l.link_role='primary' "
                    + "WHERE c.identity_id=? AND c.deleted_at IS NULL ORDER BY COALESCE(c.last_message_at, c.created_at) DESC, c.rowid DESC",
            owner);
        for (int i = 0; i < arr.length(); i++) {
            JSONObject row = arr.getJSONObject(i);
            if (coaches.contains(row.optString("id"))) row.put("conversation_role", "coach");
        }
        return arr;
    }

    private Object readConversationConfigLive(SQLiteDatabase main, String owner, String cid) throws Exception {
        try (Cursor c = main.rawQuery(
                "SELECT cc.*, p.display_name AS provider_display_name, m.model_id, m.display_name AS model_display_name "
                        + "FROM conversation_config cc JOIN conversation cv ON cv.id=cc.conversation_id "
                        + "JOIN provider_profile p ON p.id=cc.provider_profile_id "
                        + "JOIN provider_model m ON m.id=cc.provider_model_id "
                        + "WHERE cc.conversation_id=? AND cv.identity_id=?",
                new String[]{cid, owner})) {
            if (!c.moveToFirst()) return JSONObject.NULL;
            return rowToJson(c);
        }
    }

    private ApiResponse handleConversationDetailLive(SQLiteDatabase main, SQLiteDatabase learning, String owner, String cid) throws Exception {
        JSONObject conv = null;
        try (Cursor c = main.rawQuery(
                "SELECT * FROM conversation WHERE id=? AND identity_id=? AND deleted_at IS NULL",
                new String[]{cid, owner})) {
            if (c.moveToFirst()) conv = rowToJson(c);
        }
        if (conv == null) {
            PendingConversation pc = PENDING_CONVERSATIONS.get(cid);
            if (pc != null && owner.equals(pc.ownerId)) conv = pc.toJson();
        }
        if (conv == null) return ApiResponse.error(404, "对话不存在");
        if (exists(learning, "SELECT 1 FROM learning_coach_conversation WHERE owner_id=? AND conversation_id=?", owner, cid)) {
            conv.put("conversation_role", "coach");
        }
        JSONArray messages = listMessagesLive(main, cid);
        JSONObject activeRun = null;
        for (FastRun fr : FAST_RUNS.values()) {
            if (!fr.committed && cid.equals(fr.conversationId) && owner.equals(fr.ownerId)) {
                appendFastRunMessages(messages, fr);
                if (!fr.finished) activeRun = fr.publicRunJson();
            }
        }
        JSONObject out = new JSONObject()
            .put("conversation", conv)
            .put("context", JSONObject.NULL)
            .put("messages", messages)
            .put("active_run", activeRun == null ? JSONObject.NULL : activeRun);
        return ApiResponse.json(200, out.toString());
    }

    private JSONArray listMessagesLive(SQLiteDatabase main, String cid) throws Exception {
        JSONArray list = new JSONArray();
        try (Cursor c = main.rawQuery(
                "SELECT m.*, r.config_snapshot_json FROM message m LEFT JOIN ai_run r "
                        + "ON r.response_message_id=m.id OR r.request_message_id=m.id "
                        + "WHERE m.conversation_id=? ORDER BY m.sequence",
                new String[]{cid})) {
            String prevId = null;
            while (c.moveToNext()) {
                JSONObject item = rowToJson(c);
                String snapStr = item.isNull("config_snapshot_json") ? "{}" : item.optString("config_snapshot_json", "{}");
                item.remove("config_snapshot_json");
                JSONObject snap = new JSONObject(snapStr);
                JSONObject reply = snap.optJSONObject("reply");
                item.put("attachment_version_ids", snap.has("attachment_version_ids") ? snap.optJSONArray("attachment_version_ids") : new JSONArray());
                item.put("branch_conclusion", snap.has("branch_merge") && !snap.isNull("branch_merge"));
                if (reply != null && reply.has("parent_answer_id")) {
                    item.put("parent_message_id", "user".equals(item.optString("role"))
                        ? reply.opt("parent_answer_id") : reply.opt("question_id"));
                } else {
                    item.put("parent_message_id", prevId == null ? JSONObject.NULL : prevId);
                }
                if ("assistant".equals(item.optString("role"))) {
                    item.put("can_continue", false);
                    item.put("search_trace", snap.has("search_trace") ? snap.opt("search_trace") : JSONObject.NULL);
                    item.put("generation_trace", snap.has("generation_trace") ? snap.opt("generation_trace") : JSONObject.NULL);
                }
                prevId = item.getString("id");
                list.put(item);
            }
        }
        return list;
    }

    private void appendFastRunMessages(JSONArray messages, FastRun fr) throws Exception {
        boolean hasUser = false, hasAsst = false;
        for (int i = 0; i < messages.length(); i++) {
            String id = messages.getJSONObject(i).optString("id");
            if (fr.userMessageId.equals(id)) hasUser = true;
            if (fr.assistantMessageId.equals(id)) hasAsst = true;
        }
        if (!hasUser) {
            messages.put(new JSONObject()
                .put("id", fr.userMessageId)
                .put("conversation_id", fr.conversationId)
                .put("role", "user")
                .put("content", fr.userContent)
                .put("reasoning_content", "")
                .put("sequence", fr.userSequence)
                .put("status", "complete")
                .put("client_message_id", fr.clientMessageId)
                .put("parent_message_id", fr.parentMessageId == null ? JSONObject.NULL : fr.parentMessageId)
                .put("attachment_version_ids", new JSONArray())
                .put("branch_conclusion", false)
                .put("created_at", fr.createdAt)
                .put("updated_at", fr.createdAt));
        }
        if (!hasAsst) {
            String msgStatus = !fr.finished ? "streaming" : "succeeded".equals(fr.status) ? "complete" : fr.status;
            messages.put(new JSONObject()
                .put("id", fr.assistantMessageId)
                .put("conversation_id", fr.conversationId)
                .put("role", "assistant")
                .put("content", fr.content.toString())
                .put("reasoning_content", fr.reasoning.toString())
                .put("sequence", fr.userSequence + 1)
                .put("status", msgStatus)
                .put("client_message_id", JSONObject.NULL)
                .put("parent_message_id", fr.userMessageId)
                .put("attachment_version_ids", new JSONArray())
                .put("branch_conclusion", false)
                .put("can_continue", false)
                .put("created_at", fr.createdAt)
                .put("updated_at", fr.finishedAt == null ? fr.createdAt : fr.finishedAt));
        }
    }

    // ------------------------------------------------------------------
    // Direct External Action 1: Provider Balance (real HTTPS)
    // ------------------------------------------------------------------
    private static final class BalanceCfg {
        String method = "GET";
        String url = "";
        String path = "data.balance";
        String header = "Authorization: Bearer {{apiKey}}";
        String body = "";
        int intervalMinutes = 0;
        boolean afterReply = true;

        JSONObject toJson() throws Exception {
            return new JSONObject()
                .put("method", method)
                .put("url", url)
                .put("path", path)
                .put("header", header)
                .put("body", body)
                .put("interval_minutes", intervalMinutes)
                .put("after_reply", afterReply);
        }

        String binding(String baseUrl, int credentialVersion) throws Exception {
            // Exact match to backend/app/provider_balance.py:_binding
            // json.dumps([base_url, credential_version, query], sort_keys=True) with default separators (", ", ": ")
            StringBuilder q = new StringBuilder("{");
            q.append("\"body\": ").append(JSONObject.quote(body))
             .append(", \"header\": ").append(JSONObject.quote(header))
             .append(", \"method\": ").append(JSONObject.quote(method))
             .append(", \"path\": ").append(JSONObject.quote(path))
             .append(", \"url\": ").append(JSONObject.quote(url)).append("}");
            String raw = "[" + JSONObject.quote(baseUrl) + ", " + credentialVersion + ", " + q + "]";
            return sha256String(raw);
        }
    }

    private BalanceCfg loadBalanceSettings(File credDir, Map<String, Object> profile) {
        BalanceCfg cfg = new BalanceCfg();
        String baseUrl = String.valueOf(profile.get("base_url"));
        String pid = String.valueOf(profile.get("id"));
        String raw = readFernetValue(credDir, "balance:" + pid);
        if (raw != null && !raw.isEmpty()) {
            try {
                JSONObject stored = new JSONObject(raw);
                if (baseUrl.equals(stored.optString("provider_base_url", baseUrl))) {
                    cfg.method = stored.optString("method", "GET");
                    cfg.url = stored.optString("url", "");
                    cfg.path = stored.optString("path", "data.balance");
                    cfg.header = stored.optString("header", "Authorization: Bearer {{apiKey}}");
                    cfg.body = stored.optString("body", "");
                    cfg.intervalMinutes = stored.optInt("interval_minutes", 0);
                    cfg.afterReply = stored.optBoolean("after_reply", true);
                    return cfg;
                }
            } catch (Throwable ignored) {}
        }
        String host = hostOf(baseUrl);
        if ("api.deepseek.com".equals(host)) {
            cfg.url = "https://api.deepseek.com/user/balance";
            cfg.path = "balance_infos[0].total_balance";
        } else if ("api.moonshot.cn".equals(host) || "api.moonshot.ai".equals(host)) {
            cfg.url = "https://" + host + "/v1/users/me/balance";
            cfg.path = "data.available_balance";
        }
        return cfg;
    }

    private JSONObject readLastBalanceSnapshot(File credDir, String providerId, String binding) {
        JSONObject fromFile = null;
        String raw = readFernetValue(credDir, "balance-last:" + providerId);
        if (raw != null && !raw.isEmpty()) {
            try {
                JSONObject saved = new JSONObject(raw);
                if (binding.equals(saved.optString("binding"))) {
                    fromFile = saved.optJSONObject("result");
                }
            } catch (Throwable ignored) {}
        }
        PendingBalance mem = BALANCE_CACHE.get(providerId);
        if (mem != null && binding.equals(mem.binding)) {
            if (fromFile == null || mem.updatedAt >= fromFile.optDouble("updated_at", 0.0)) {
                try { return new JSONObject(mem.snapshotJson); } catch (Throwable ignored) {}
            }
        }
        return fromFile;
    }

    private ApiResponse handleBalanceSettings(SQLiteDatabase main, File credDir, String owner, String providerId) throws Exception {
        Map<String, Object> profile = findProvider(main, owner, providerId);
        if (profile == null) return ApiResponse.error(404, "提供方不存在");
        BalanceCfg cfg = loadBalanceSettings(credDir, profile);
        String binding = cfg.binding(String.valueOf(profile.get("base_url")), asInt(profile.get("credential_version")));
        JSONObject last = readLastBalanceSnapshot(credDir, providerId, binding);
        JSONObject res = cfg.toJson().put("last_balance", last == null ? JSONObject.NULL : last);
        return ApiResponse.json(200, res.toString());
    }

    private ApiResponse handleBalanceLast(SQLiteDatabase main, File credDir, String owner, String providerId) throws Exception {
        Map<String, Object> profile = findProvider(main, owner, providerId);
        if (profile == null) return ApiResponse.error(404, "提供方不存在");
        BalanceCfg cfg = loadBalanceSettings(credDir, profile);
        String binding = cfg.binding(String.valueOf(profile.get("base_url")), asInt(profile.get("credential_version")));
        JSONObject last = readLastBalanceSnapshot(credDir, providerId, binding);
        return ApiResponse.json(200, last == null ? "null" : last.toString());
    }

    private ApiResponse handleBalanceRefresh(SQLiteDatabase main, File credDir, String owner, String providerId) throws Exception {
        Map<String, Object> profile = findProvider(main, owner, providerId);
        if (profile == null) return ApiResponse.error(404, "提供方不存在");
        BalanceCfg cfg = loadBalanceSettings(credDir, profile);
        String baseUrl = String.valueOf(profile.get("base_url"));
        if (cfg.url.isEmpty() || "api.openai.com".equals(hostOf(baseUrl))) {
            return ApiResponse.error(400, "请先配置余额查询地址");
        }
        String key = readFernetValue(credDir, String.valueOf(profile.get("credential_key")));
        if (key == null || key.isEmpty()) return ApiResponse.error(400, "请先保存提供方密钥");

        URI uri;
        try { uri = URI.create(cfg.url); }
        catch (Exception e) { return ApiResponse.error(400, "请填写有效的 HTTPS 查询地址"); }
        if (!"https".equalsIgnoreCase(uri.getScheme()) || uri.getHost() == null
                || uri.getUserInfo() != null || uri.getFragment() != null) {
            return ApiResponse.error(400, "请填写有效的 HTTPS 查询地址");
        }
        Map<String, String> reqHeaders = new LinkedHashMap<>();
        for (String line : cfg.header.split("\\r?\\n")) {
            if (line.trim().isEmpty()) continue;
            int sep = line.indexOf(':');
            if (sep <= 0) return ApiResponse.error(400, "请按“名称: 值”填写查询请求头");
            String name = line.substring(0, sep).trim();
            String val = line.substring(sep + 1).trim();
            if (!HEADER_NAME.matcher(name).matches() || FORBIDDEN_HEADERS.contains(name.toLowerCase(Locale.ROOT))) {
                return ApiResponse.error(400, "请按“名称: 值”填写查询请求头");
            }
            reqHeaders.put(name, val.replace("{{apiKey}}", key));
        }
        byte[] postBody = null;
        if ("POST".equals(cfg.method) && !cfg.body.trim().isEmpty()) {
            try {
                // Validate JSON
                Object parsed = new org.json.JSONTokener(cfg.body).nextValue();
                if (parsed == null) throw new IllegalArgumentException();
                postBody = cfg.body.getBytes(StandardCharsets.UTF_8);
            } catch (Exception e) {
                return ApiResponse.error(400, "查询请求体需要有效的 JSON");
            }
        }

        HttpURLConnection conn = null;
        byte[] responseBytes;
        try {
            conn = (HttpURLConnection) new URL(cfg.url).openConnection();
            conn.setInstanceFollowRedirects(false);
            conn.setConnectTimeout(15000);
            conn.setReadTimeout(15000);
            conn.setRequestMethod(cfg.method);
            for (Map.Entry<String, String> h : reqHeaders.entrySet()) {
                conn.setRequestProperty(h.getKey(), h.getValue());
            }
            if (postBody != null) {
                conn.setDoOutput(true);
                if (!reqHeaders.containsKey("Content-Type")) conn.setRequestProperty("Content-Type", "application/json");
                try (OutputStream os = conn.getOutputStream()) { os.write(postBody); }
            }
            int code = conn.getResponseCode();
            if (code < 200 || code >= 300) {
                return ApiResponse.error(400, "余额查询失败（HTTP " + code + "）");
            }
            ByteArrayOutputStream buf = new ByteArrayOutputStream();
            try (InputStream is = conn.getInputStream()) {
                byte[] chunk = new byte[8192];
                int n;
                while ((n = is.read(chunk)) != -1) {
                    buf.write(chunk, 0, n);
                    if (buf.size() > 512 * 1024) return ApiResponse.error(400, "余额响应过大");
                }
            }
            responseBytes = buf.toByteArray();
        } catch (IOException e) {
            return ApiResponse.error(400, "无法连接余额查询服务");
        } finally {
            if (conn != null) conn.disconnect();
        }

        try {
            Object current = new org.json.JSONTokener(new String(responseBytes, StandardCharsets.UTF_8)).nextValue();
            String normPath = cfg.path.replaceAll("\\[(\\d+)\\]", ".$1");
            Object parent = null;
            for (String part : normPath.split("\\.")) {
                if (part.isEmpty()) continue;
                parent = current;
                if (current instanceof JSONArray) {
                    current = ((JSONArray) current).get(Integer.parseInt(part));
                } else if (current instanceof JSONObject) {
                    if (!((JSONObject) current).has(part)) throw new IllegalArgumentException();
                    current = ((JSONObject) current).get(part);
                } else {
                    throw new IllegalArgumentException();
                }
            }
            if (current == null || current == JSONObject.NULL) throw new IllegalArgumentException();
            String amountStr = String.valueOf(current);
            new BigDecimal(amountStr); // validates finite decimal
            String currency = null;
            if (parent instanceof JSONObject) {
                Object u = ((JSONObject) parent).opt("currency");
                if (u instanceof String && ((String) u).length() <= 8) currency = (String) u;
            }
            JSONObject result = new JSONObject()
                .put("amount", amountStr)
                .put("currency", currency == null ? JSONObject.NULL : currency);
            double updatedAt = System.currentTimeMillis() / 1000.0;
            JSONObject snapshot = new JSONObject(result.toString()).put("updated_at", updatedAt);
            String binding = cfg.binding(baseUrl, asInt(profile.get("credential_version")));
            BALANCE_CACHE.put(providerId, new PendingBalance(providerId, binding, snapshot.toString(), updatedAt));
            return ApiResponse.json(200, result.toString());
        } catch (Exception e) {
            return ApiResponse.error(400, "响应中没有找到指定的余额数值");
        }
    }

    // ------------------------------------------------------------------
    // Direct External Action 2: Fast-path chat message & real HTTPS SSE
    // ------------------------------------------------------------------
    private ApiResponse handleCreateConversation(String owner, byte[] body) throws Exception {
        JSONObject payload = body != null && body.length > 0
            ? new JSONObject(new String(body, StandardCharsets.UTF_8)) : new JSONObject();
        String scope = payload.optString("context_scope", "independent");
        if (!"independent".equals(scope) || !payload.isNull("task_id") || !payload.isNull("target_id")) {
            return null; // Let Python create task/plan-linked conversations.
        }
        String title = payload.optString("title", "").trim();
        if (title.isEmpty()) title = "新的学习对话";
        String id = UUID.randomUUID().toString();
        PendingConversation pc = new PendingConversation(id, owner, title, utcNow());
        PENDING_CONVERSATIONS.put(id, pc);
        JSONObject detail = new JSONObject()
            .put("conversation", pc.toJson())
            .put("context", JSONObject.NULL)
            .put("messages", new JSONArray())
            .put("active_run", JSONObject.NULL);
        return ApiResponse.json(201, detail.toString());
    }

    private ApiResponse handleFastSendMessage(File root, SQLiteDatabase main, SQLiteDatabase learning,
                                              String owner, String convId, byte[] body) throws Exception {
        if (body == null || body.length == 0) return null;
        JSONObject payload = new JSONObject(new String(body, StandardCharsets.UTF_8));
        String text = payload.optString("content", "").trim();
        String clientMsgId = payload.optString("client_message_id", "").trim();
        if (text.isEmpty() || clientMsgId.isEmpty()) return null;

        // Complex features defer seamlessly to Python's full AiRunManager + HarnessRuntime.
        if (!payload.isNull("regenerate_message_id") || !payload.isNull("edit_message_id")
                || !payload.isNull("interactive_attempt") || !payload.isNull("teaching_action")) {
            return null;
        }
        JSONArray attachments = payload.optJSONArray("attachment_version_ids");
        if (attachments != null && attachments.length() > 0) return null;
        JSONObject search = payload.optJSONObject("search");
        if (search != null && !"off".equals(search.optString("mode", "off"))) return null;
        if (exists(learning, "SELECT 1 FROM learning_coach_conversation WHERE owner_id=? AND conversation_id=?", owner, convId)) return null;
        if (exists(learning, "SELECT 1 FROM learning_room_conversation WHERE owner_id=? AND conversation_id=?", owner, convId)) return null;

        // Idempotency check
        String dedupKey = convId + ":" + clientMsgId;
        String existingRunId = CLIENT_MSG_TO_RUN.get(dedupKey);
        if (existingRunId != null && FAST_RUNS.containsKey(existingRunId)) {
            FastRun existing = FAST_RUNS.get(existingRunId);
            JSONArray msgs = listMessagesLive(main, convId);
            appendFastRunMessages(msgs, existing);
            return ApiResponse.json(202, new JSONObject()
                .put("run", existing.publicRunJson()).put("created", false).put("messages", msgs).toString());
        }

        // Verify conversation ownership (SQLite or provisional pending conversation)
        boolean newConv = false;
        String convTitle = "";
        try (Cursor c = main.rawQuery(
                "SELECT title, context_scope FROM conversation WHERE id=? AND identity_id=? AND deleted_at IS NULL",
                new String[]{convId, owner})) {
            if (c.moveToFirst()) {
                if (!"independent".equals(c.getString(1))) return null;
                convTitle = c.getString(0);
            } else {
                PendingConversation pc = PENDING_CONVERSATIONS.get(convId);
                if (pc == null || !owner.equals(pc.ownerId)) return null;
                newConv = true;
                convTitle = pc.title;
            }
        }

        // A nonempty branch needs the live compaction policy, checkpoints and overflow recovery.
        if (!payload.isNull("parent_message_id")
                || exists(main, "SELECT 1 FROM message WHERE conversation_id=? LIMIT 1", convId)) return null;
        for (FastRun prior : FAST_RUNS.values()) {
            if (!prior.committed && convId.equals(prior.conversationId)) return null;
        }

        // Resolve provider & model
        File credDir = child(root, "runtime/credentials");
        ResolvedRuntime rt = resolveChatRuntime(main, credDir, owner, convId, payload.optJSONObject("model_override"));
        if (rt == null) return null;
        if (rt.apiKey == null || rt.apiKey.isEmpty()) {
            return ApiResponse.error(400, "请先保存提供方 API 密钥");
        }

        JSONArray existingMsgs = new JSONArray();
        List<JSONObject> history = new ArrayList<>();
        history.add(new JSONObject().put("role", "user").put("content", text));

        String runId = UUID.randomUUID().toString();
        String userMsgId = UUID.randomUUID().toString();
        String asstMsgId = UUID.randomUUID().toString();
        FastRun run = new FastRun(
            runId, owner, convId, newConv, convTitle, clientMsgId, userMsgId, asstMsgId,
            null, text, 0, rt.providerProfileId, rt.providerModelId,
            rt.protocol, rt.model, utcNow(), root
        );
        FAST_RUNS.put(runId, run);
        CLIENT_MSG_TO_RUN.put(dedupKey, runId);
        FAST_RUN_POOL.execute(() -> executeFastRun(run, rt, history));

        appendFastRunMessages(existingMsgs, run);
        return ApiResponse.json(202, new JSONObject()
            .put("run", run.publicRunJson())
            .put("created", true)
            .put("messages", existingMsgs).toString());
    }

    private static final class ResolvedRuntime {
        String providerProfileId;
        String providerModelId;
        String baseUrl;
        String protocol;
        String model;
        String apiKey;
        int timeoutSeconds;
    }

    private ResolvedRuntime resolveChatRuntime(SQLiteDatabase main, File credDir, String owner,
                                               String convId, JSONObject override) throws Exception {
        String profileId = null, modelRowId = null;
        if (override != null && override.optJSONObject("model") != null) {
            JSONObject m = override.optJSONObject("model");
            profileId = m.optString("provider_profile_id", null);
            modelRowId = m.optString("provider_model_id", null);
        }
        if (profileId == null) {
            try (Cursor c = main.rawQuery(
                    "SELECT provider_profile_id, provider_model_id FROM conversation_config WHERE conversation_id=?",
                    new String[]{convId})) {
                if (c.moveToFirst()) {
                    profileId = c.getString(0);
                    modelRowId = c.getString(1);
                }
            }
        }
        Map<String, Object> profile = profileId != null
            ? findProvider(main, owner, profileId)
            : findDefaultProvider(main, owner);
        if (profile == null) return null;
        ResolvedRuntime rt = new ResolvedRuntime();
        rt.providerProfileId = String.valueOf(profile.get("id"));
        rt.baseUrl = String.valueOf(profile.get("base_url")).trim().replaceAll("/+$", "");
        if (!isSafeProviderUrl(rt.baseUrl)) return null;
        rt.timeoutSeconds = Math.max(10, Math.min(600, asInt(profile.get("request_timeout_seconds"))));
        rt.apiKey = readFernetValue(credDir, String.valueOf(profile.get("credential_key")));
        rt.protocol = resolveProtocol(credDir, rt.providerProfileId, rt.baseUrl);
        if (modelRowId == null && profile.get("default_model_id") != null) {
            modelRowId = String.valueOf(profile.get("default_model_id"));
        }
        rt.providerModelId = modelRowId;
        rt.model = String.valueOf(profile.get("model"));
        if (modelRowId != null) {
            String m = scalar(main, "SELECT model_id FROM provider_model WHERE id=? AND provider_profile_id=?", modelRowId, rt.providerProfileId);
            if (m != null && !m.isEmpty()) rt.model = m;
        }
        if (rt.model == null || rt.model.isEmpty()) return null;
        return rt;
    }

    private void executeFastRun(FastRun run, ResolvedRuntime rt, List<JSONObject> messages) {
        HttpURLConnection conn = null;
        try {
            run.status = "running";
            String endpoint;
            JSONObject body = new JSONObject();
            Map<String, String> headers = new LinkedHashMap<>();
            headers.put("Content-Type", "application/json");
            headers.put("Accept", "text/event-stream");

            if ("openai_responses".equals(rt.protocol)) {
                endpoint = rt.baseUrl.endsWith("/responses") ? rt.baseUrl : rt.baseUrl + "/responses";
                headers.put("Authorization", "Bearer " + rt.apiKey);
                body.put("model", rt.model).put("stream", true).put("store", false);
                JSONArray input = new JSONArray();
                for (JSONObject m : messages) input.put(new JSONObject().put("role", m.getString("role")).put("content", m.getString("content")));
                body.put("input", input);
            } else if ("anthropic".equals(rt.protocol)) {
                endpoint = rt.baseUrl.endsWith("/messages") ? rt.baseUrl : rt.baseUrl + "/messages";
                headers.put("x-api-key", rt.apiKey);
                headers.put("anthropic-version", "2023-06-01");
                JSONArray converted = new JSONArray();
                for (JSONObject m : messages) {
                    if (!"system".equals(m.getString("role"))) converted.put(m);
                }
                body.put("model", rt.model).put("max_tokens", 8192).put("stream", true).put("messages", converted);
            } else if ("google".equals(rt.protocol)) {
                String modelId = rt.model.startsWith("models/") ? rt.model.substring("models/".length()) : rt.model;
                endpoint = rt.baseUrl + "/models/" + urlEncode(modelId) + ":streamGenerateContent?alt=sse";
                headers.put("x-goog-api-key", rt.apiKey);
                JSONArray contents = new JSONArray();
                for (JSONObject m : messages) {
                    String role = "assistant".equals(m.getString("role")) ? "model" : "user";
                    contents.put(new JSONObject().put("role", role).put("parts", new JSONArray().put(new JSONObject().put("text", m.getString("content")))));
                }
                body.put("contents", contents);
            } else {
                endpoint = rt.baseUrl.endsWith("/chat/completions") ? rt.baseUrl : rt.baseUrl + "/chat/completions";
                headers.put("Authorization", "Bearer " + rt.apiKey);
                JSONArray arr = new JSONArray();
                for (JSONObject m : messages) arr.put(m);
                body.put("model", rt.model).put("messages", arr).put("stream", true);
            }

            conn = (HttpURLConnection) new URL(endpoint).openConnection();
            run.activeConnection = conn;
            conn.setInstanceFollowRedirects(false);
            conn.setConnectTimeout(10000);
            conn.setReadTimeout(Math.min(60000, rt.timeoutSeconds * 1000));
            conn.setRequestMethod("POST");
            conn.setDoOutput(true);
            for (Map.Entry<String, String> h : headers.entrySet()) conn.setRequestProperty(h.getKey(), h.getValue());
            try (OutputStream os = conn.getOutputStream()) {
                os.write(body.toString().getBytes(StandardCharsets.UTF_8));
            }
            int code = conn.getResponseCode();
            if (code < 200 || code >= 300) {
                String kind = (code == 401 || code == 403) ? "auth_error" : code == 429 ? "rate_limited" : code == 404 ? "endpoint_not_found" : code >= 500 ? "upstream_error" : "request_error";
                String msg = (code == 401 || code == 403) ? "提供方拒绝了当前 API 密钥" : code == 429 ? "提供方限流，请稍后重试" : "提供方请求失败（HTTP " + code + "）";
                run.complete("failed", kind, msg);
                return;
            }
            try (BufferedReader reader = new BufferedReader(new InputStreamReader(conn.getInputStream(), StandardCharsets.UTF_8))) {
                String line;
                boolean inThink = false;
                while ((line = reader.readLine()) != null) {
                    if (run.cancelRequested) break;
                    String trimmed = line.trim();
                    if (!trimmed.startsWith("data:")) continue;
                    String data = trimmed.substring(5).trim();
                    if (data.isEmpty() || "[DONE]".equals(data)) continue;
                    JSONObject obj;
                    try { obj = new JSONObject(data); } catch (Exception e) { continue; }
                    if ("openai_responses".equals(rt.protocol)) {
                        String type = obj.optString("type");
                        if ("response.output_text.delta".equals(type)) run.appendDelta("content", obj.optString("delta"));
                        else if ("response.reasoning_text.delta".equals(type) || "response.reasoning_summary_text.delta".equals(type)) {
                            run.appendDelta("reasoning", obj.optString("delta"));
                        }
                    } else if ("anthropic".equals(rt.protocol)) {
                        if ("content_block_delta".equals(obj.optString("type"))) {
                            JSONObject d = obj.optJSONObject("delta");
                            if (d != null) {
                                if ("text_delta".equals(d.optString("type"))) run.appendDelta("content", d.optString("text"));
                                else if ("thinking_delta".equals(d.optString("type"))) run.appendDelta("reasoning", d.optString("thinking"));
                            }
                        }
                    } else if ("google".equals(rt.protocol)) {
                        JSONArray cands = obj.optJSONArray("candidates");
                        if (cands != null && cands.length() > 0) {
                            JSONObject contentObj = cands.getJSONObject(0).optJSONObject("content");
                            JSONArray parts = contentObj == null ? null : contentObj.optJSONArray("parts");
                            if (parts != null) {
                                for (int i = 0; i < parts.length(); i++) {
                                    JSONObject p = parts.getJSONObject(i);
                                    String t = p.optString("text", "");
                                    if (!t.isEmpty()) run.appendDelta(p.optBoolean("thought", false) ? "reasoning" : "content", t);
                                }
                            }
                        }
                    } else {
                        JSONArray choices = obj.optJSONArray("choices");
                        if (choices != null && choices.length() > 0) {
                            JSONObject delta = choices.getJSONObject(0).optJSONObject("delta");
                            if (delta != null) {
                                String rc = delta.isNull("reasoning_content") ? null : delta.optString("reasoning_content", null);
                                if (rc != null && !rc.isEmpty()) run.appendDelta("reasoning", rc);
                                String c = delta.isNull("content") ? null : delta.optString("content", null);
                                if (c != null && !c.isEmpty()) {
                                    if (c.contains("<think>") || c.contains("</think>") || inThink) {
                                        int pos = 0;
                                        while (pos < c.length()) {
                                            String marker = inThink ? "</think>" : "<think>";
                                            int idx = c.indexOf(marker, pos);
                                            if (idx >= 0) {
                                                run.appendDelta(inThink ? "reasoning" : "content", c.substring(pos, idx));
                                                inThink = !inThink;
                                                pos = idx + marker.length();
                                            } else {
                                                run.appendDelta(inThink ? "reasoning" : "content", c.substring(pos));
                                                break;
                                            }
                                        }
                                    } else {
                                        run.appendDelta("content", c);
                                    }
                                }
                            }
                        }
                    }
                }
            }
            if (run.cancelRequested) {
                run.complete("canceled", null, null);
            } else if (run.content.toString().trim().isEmpty()) {
                run.complete("failed", "empty_response", "提供方没有返回回答正文");
            } else {
                run.complete("succeeded", null, null);
            }
        } catch (IOException e) {
            if (run.cancelRequested) run.complete("canceled", null, null);
            else run.complete("failed", "network_error", "无法连接提供方");
        } catch (Throwable e) {
            run.complete("failed", "internal_error", "AI 运行失败");
        } finally {
            run.activeConnection = null;
            if (conn != null) conn.disconnect();
            writeCrashRecoveryJournal(run);
            LocalRuntimeService.notifyFastRunFinished(run);
        }
    }

    private static void cancelFastRun(FastRun run) {
        run.cancelRequested = true;
        HttpURLConnection conn = run.activeConnection;
        if (conn != null) {
            try { conn.disconnect(); } catch (Throwable ignored) {}
        }
        run.complete("canceled", null, null);
    }

    private void streamFastRun(FastRun run, OutputStream out) throws IOException {
        LinkedBlockingQueue<String> queue = new LinkedBlockingQueue<>(256);
        String snapshot;
        boolean alreadyFinished;
        synchronized (run) {
            run.subscribers.add(queue);
            snapshot = run.snapshotFrame();
            alreadyFinished = run.finished;
        }
        try {
            out.write(snapshot.getBytes(StandardCharsets.UTF_8));
            out.flush();
            if (!alreadyFinished) {
                while (true) {
                    String frame;
                    try {
                        frame = queue.poll(15, TimeUnit.SECONDS);
                    } catch (InterruptedException e) {
                        return;
                    }
                    if (frame == null) {
                        out.write(": keep-alive\n\n".getBytes(StandardCharsets.UTF_8));
                        out.flush();
                        continue;
                    }
                    if ("__EOF__".equals(frame)) break;
                    if ("__RESYNC__".equals(frame)) {
                        String resync = run.snapshotFrame();
                        out.write(resync.getBytes(StandardCharsets.UTF_8));
                        out.flush();
                        if (run.finished) break;
                        continue;
                    }
                    out.write(frame.getBytes(StandardCharsets.UTF_8));
                    out.flush();
                }
            }
            out.write(run.finalFrame().getBytes(StandardCharsets.UTF_8));
            out.flush();
        } finally {
            run.subscribers.remove(queue);
        }
    }

    private void writeCrashRecoveryJournal(FastRun run) {
        try {
            File dir = new File(run.workspaceRoot, "runtime/pending-native-runs");
            Files.createDirectories(dir.toPath());
            File target = new File(dir, run.runId + ".json");
            File temp = new File(dir, "." + run.runId + ".tmp");
            byte[] bytes = run.commitPayloadJson().toString().getBytes(StandardCharsets.UTF_8);
            try (FileOutputStream fos = new FileOutputStream(temp)) {
                fos.write(bytes);
                fos.getFD().sync();
            }
            Os.chmod(temp.getAbsolutePath(), 0600);
            Files.move(temp.toPath(), target.toPath(), StandardCopyOption.ATOMIC_MOVE);
        } catch (Throwable ignored) {}
    }

    private boolean hasPendingForConversation(String cid) {
        if (PENDING_CONVERSATIONS.containsKey(cid)) return true;
        for (FastRun r : FAST_RUNS.values()) {
            if (!r.committed && cid.equals(r.conversationId)) return true;
        }
        return false;
    }

    // ------------------------------------------------------------------
    // Workspace, Auth, SQLite & Utility helpers
    // ------------------------------------------------------------------
    private static JSONObject authenticate(SQLiteDatabase main, String cookieHeader) throws Exception {
        if (cookieHeader == null || cookieHeader.isEmpty()) return null;
        String token = null;
        for (String pair : cookieHeader.split(";")) {
            String trimmed = pair.trim();
            if (trimmed.startsWith("nautilus_session=")) {
                token = trimmed.substring("nautilus_session=".length()).trim();
                break;
            }
        }
        if (token == null || token.isEmpty()) return null;
        String hash = sha256String(token);
        try (Cursor c = main.rawQuery(
                "SELECT i.id, i.device_id, i.display_name, i.timezone, i.created_at, i.updated_at "
                        + "FROM sessions s JOIN local_identity i ON i.id=s.identity_id "
                        + "WHERE s.token_hash=? AND s.revoked_at IS NULL LIMIT 1",
                new String[]{hash})) {
            if (!c.moveToFirst()) return null;
            return new JSONObject()
                .put("id", c.getString(0))
                .put("device_id", c.getString(1))
                .put("display_name", c.getString(2))
                .put("timezone", c.getString(3))
                .put("created_at", c.getString(4))
                .put("updated_at", c.getString(5));
        }
    }

    private static File child(File root, String relative) throws IOException {
        File path = new File(root, relative);
        for (File current = path; current != null && !current.equals(root); current = current.getParentFile()) {
            if (Files.isSymbolicLink(current.toPath())) throw new IOException("Workspace path symlink blocked");
        }
        return path;
    }

    private static boolean dbReady(File root, File db) throws Exception {
        String dirRel = "runtime/purge-" + db.getName();
        if (child(root, dirRel + "/sync-v3-restore/intent.json").exists()) return false;
        for (String sfx : new String[]{"-wal", "-shm", "-journal"}) child(root, db.getName() + sfx);
        File dir = child(root, dirRel);
        if (!dir.exists()) return true;
        File[] receipts = dir.listFiles((p, n) -> n.endsWith(".json") && !n.equals("backups.json"));
        if (receipts == null) return false;
        for (File receipt : receipts) {
            JSONObject r = new JSONObject(new String(Files.readAllBytes(child(dir, receipt.getName()).toPath()), StandardCharsets.UTF_8));
            if (!"complete".equals(r.optString("status"))) return false;
        }
        return true;
    }

    private static SQLiteDatabase openReadOnly(File file) {
        return SQLiteDatabase.openDatabase(file.getPath(), null,
            SQLiteDatabase.OPEN_READONLY | SQLiteDatabase.NO_LOCALIZED_COLLATORS,
            db -> { throw new SQLiteDatabaseCorruptException("Database recovery required"); });
    }

    private static Map<String, Object> findProvider(SQLiteDatabase main, String owner, String providerId) {
        try (Cursor c = main.rawQuery(
                "SELECT * FROM provider_profile WHERE identity_id=? AND id=? AND deleted_at IS NULL LIMIT 1",
                new String[]{owner, providerId})) {
            return c.moveToFirst() ? rowToMap(c) : null;
        }
    }

    private static Map<String, Object> findDefaultProvider(SQLiteDatabase main, String owner) {
        try (Cursor c = main.rawQuery(
                "SELECT * FROM provider_profile WHERE identity_id=? AND deleted_at IS NULL ORDER BY is_default DESC, created_at ASC LIMIT 1",
                new String[]{owner})) {
            return c.moveToFirst() ? rowToMap(c) : null;
        }
    }

    private static String resolveProtocol(File credDir, String providerId, String baseUrl) {
        String saved = readFernetValue(credDir, "provider-protocol:" + providerId);
        if (saved != null && (saved.equals("openai_compatible") || saved.equals("openai_responses")
                || saved.equals("anthropic") || saved.equals("google"))) {
            return saved;
        }
        String host = hostOf(baseUrl);
        if (host.contains("anthropic")) return "anthropic";
        if (host.contains("generativelanguage.googleapis.com")) return "google";
        return "openai_compatible";
    }

    private static String readFernetValue(File credDir, String key) {
        try { return FernetStore.get(credDir, key); }
        catch (Throwable ignored) { return null; }
    }

    private static boolean isSafeProviderUrl(String url) {
        try {
            URI u = URI.create(url);
            String scheme = u.getScheme();
            String host = u.getHost();
            if (host == null || u.getUserInfo() != null || u.getQuery() != null || u.getFragment() != null) return false;
            if ("https".equalsIgnoreCase(scheme)) return true;
            if ("http".equalsIgnoreCase(scheme)) {
                String h = host.toLowerCase(Locale.ROOT);
                return "127.0.0.1".equals(h) || "localhost".equals(h) || "::1".equals(h) || "[::1]".equals(h);
            }
            return false;
        } catch (Exception e) {
            return false;
        }
    }

    private static String hostOf(String url) {
        try {
            String h = URI.create(url).getHost();
            return h == null ? "" : h.toLowerCase(Locale.ROOT);
        } catch (Exception e) {
            return "";
        }
    }

    private static String scalar(SQLiteDatabase db, String query, String... args) {
        try (Cursor c = db.rawQuery(query, args)) {
            return c.moveToFirst() && !c.isNull(0) ? c.getString(0) : null;
        }
    }

    private static boolean exists(SQLiteDatabase db, String query, String... args) {
        try (Cursor c = db.rawQuery(query, args)) { return c.moveToFirst(); }
    }

    private static Map<String, Object> rowToMap(Cursor c) {
        Map<String, Object> m = new LinkedHashMap<>();
        for (int i = 0; i < c.getColumnCount(); i++) {
            String name = c.getColumnName(i);
            switch (c.getType(i)) {
                case Cursor.FIELD_TYPE_NULL: m.put(name, null); break;
                case Cursor.FIELD_TYPE_INTEGER: m.put(name, c.getLong(i)); break;
                case Cursor.FIELD_TYPE_FLOAT: m.put(name, c.getDouble(i)); break;
                case Cursor.FIELD_TYPE_STRING: m.put(name, c.getString(i)); break;
                default: m.put(name, null);
            }
        }
        return m;
    }

    private static JSONObject rowToJson(Cursor c) throws Exception {
        JSONObject obj = new JSONObject();
        for (int i = 0; i < c.getColumnCount(); i++) {
            String name = c.getColumnName(i);
            switch (c.getType(i)) {
                case Cursor.FIELD_TYPE_NULL: obj.put(name, JSONObject.NULL); break;
                case Cursor.FIELD_TYPE_INTEGER: obj.put(name, c.getLong(i)); break;
                case Cursor.FIELD_TYPE_FLOAT: obj.put(name, c.getDouble(i)); break;
                case Cursor.FIELD_TYPE_STRING: obj.put(name, c.getString(i)); break;
                default: obj.put(name, JSONObject.NULL);
            }
        }
        return obj;
    }

    private static JSONArray queryRowsJson(SQLiteDatabase db, String sql, String... args) throws Exception {
        JSONArray arr = new JSONArray();
        try (Cursor c = db.rawQuery(sql, args)) {
            while (c.moveToNext()) arr.put(rowToJson(c));
        }
        return arr;
    }

    private static int asInt(Object v) {
        if (v instanceof Number) return ((Number) v).intValue();
        try { return Integer.parseInt(String.valueOf(v)); } catch (Exception e) { return 0; }
    }

    private static Instant parseInstant(String iso) {
        if (iso == null || iso.isEmpty()) return Instant.EPOCH;
        try { return Instant.parse(iso); }
        catch (Exception e) { return ZonedDateTime.parse(iso).toInstant(); }
    }

    private static String utcNow() {
        return DateTimeFormatter.ISO_INSTANT.format(Instant.now().truncatedTo(ChronoUnit.SECONDS));
    }

    private static String sseEvent(String event, JSONObject data) {
        return "event: " + event + "\ndata: " + data.toString() + "\n\n";
    }

    private static Map<String, String> parseQuery(String query) {
        Map<String, String> map = new HashMap<>();
        if (query == null || query.isEmpty()) return map;
        for (String part : query.split("&")) {
            if (part.isEmpty()) continue;
            int eq = part.indexOf('=');
            if (eq >= 0) map.put(urlDecode(part.substring(0, eq)), urlDecode(part.substring(eq + 1)));
            else map.put(urlDecode(part), "");
        }
        return map;
    }

    private static String urlDecode(String s) {
        try { return URLDecoder.decode(s, "UTF-8"); } catch (Exception e) { return s; }
    }

    private static String urlEncode(String s) {
        try { return URLEncoder.encode(s, "UTF-8").replace("+", "%20"); } catch (Exception e) { return s; }
    }

    private static String queryEncode(String s) {
        try { return URLEncoder.encode(s, "UTF-8"); } catch (Exception e) { return s; }
    }

    private static String sha256String(String text) throws Exception {
        byte[] digest = MessageDigest.getInstance("SHA-256").digest(text.getBytes(StandardCharsets.UTF_8));
        return toHex(digest, 0, digest.length);
    }

    private static final Object SHA_CACHE_LOCK = new Object();
    private static String shaCachedPath;
    private static long shaCachedSize = -1;
    private static long shaCachedMtime = -1;
    private static String shaCachedHex;

    private static String sha256File(File file) throws Exception {
        String p = file.getPath();
        boolean exists = file.isFile();
        long sz = exists ? file.length() : -2;
        long mt = exists ? file.lastModified() : -2;
        synchronized (SHA_CACHE_LOCK) {
            if (p.equals(shaCachedPath) && sz == shaCachedSize && mt == shaCachedMtime && shaCachedHex != null) {
                return shaCachedHex;
            }
        }
        MessageDigest md = MessageDigest.getInstance("SHA-256");
        if (exists) {
            try (InputStream is = Files.newInputStream(file.toPath())) {
                byte[] buf = new byte[8192];
                int n;
                while ((n = is.read(buf)) != -1) md.update(buf, 0, n);
            }
        }
        byte[] digest = md.digest();
        String hex = toHex(digest, 0, digest.length);
        synchronized (SHA_CACHE_LOCK) {
            shaCachedPath = p;
            shaCachedSize = sz;
            shaCachedMtime = mt;
            shaCachedHex = hex;
        }
        return hex;
    }

    private static String toHex(byte[] bytes, int offset, int length) {
        StringBuilder sb = new StringBuilder(length * 2);
        for (int i = offset; i < offset + length; i++) {
            int v = bytes[i] & 0xff;
            sb.append(Character.forDigit(v >>> 4, 16)).append(Character.forDigit(v & 0xf, 16));
        }
        return sb.toString();
    }
}
