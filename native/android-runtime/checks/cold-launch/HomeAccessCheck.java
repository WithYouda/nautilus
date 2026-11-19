package com.nautilus.pythonprobe;

import android.content.Context;
import android.content.ContextWrapper;
import android.database.sqlite.SQLiteDatabase;

import org.json.JSONObject;

import java.io.File;
import java.nio.file.Files;
import java.time.LocalDate;

/** Exercise the native authorization boundary in the measurement APK's own sandbox. */
public final class HomeAccessCheck {
    private static final String HASH =
            "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa";
    private static final LocalDate DATE = LocalDate.of(2026, 1, 2);

    private static long result(Context c) throws Exception {
        HomeReadModel.Statistics data = HomeReadModel.statistics(c, "day", DATE, null, "UTC");
        return data == null ? -1 : data.seconds;
    }

    private static void expect(long actual, long wanted) {
        if (actual != wanted)
            throw new AssertionError("access check " + actual + " expected " + wanted);
    }

    public static void run(Context app) throws Exception {
        File base = Files.createTempDirectory(app.getCacheDir().toPath(), "home-access").toFile();
        Context context =
                new ContextWrapper(app) {
                    @Override
                    public File getFilesDir() {
                        return base;
                    }
                };
        File root = new File(base, "business-workspace");
        File runtime = new File(root, "runtime");
        Files.createDirectories(runtime.toPath());
        android.content.SharedPreferences grants =
                app.getSharedPreferences("home-access", Context.MODE_PRIVATE);
        grants.edit().clear().commit();
        try (SQLiteDatabase main =
                        SQLiteDatabase.openOrCreateDatabase(
                                new File(root, "nautilus.sqlite3"), null);
                SQLiteDatabase study =
                        SQLiteDatabase.openOrCreateDatabase(
                                new File(root, "learning.sqlite3"), null)) {
            for (SQLiteDatabase db : new SQLiteDatabase[] {main, study}) {
                db.execSQL("CREATE TABLE local_identity(id TEXT PRIMARY KEY,device_id TEXT)");
                db.execSQL("INSERT INTO local_identity VALUES('owner','device')");
            }
            main.execSQL("CREATE TABLE sessions(identity_id TEXT,token_hash TEXT,revoked_at TEXT)");
            main.execSQL("INSERT INTO sessions VALUES('owner',?,NULL)", new Object[] {HASH});
            study.execSQL(
                    "CREATE TABLE study_clock_period(id TEXT,owner_id TEXT,status"
                        + " TEXT,execution_device_id TEXT)");
            study.execSQL(
                    "CREATE TABLE study_clock_interval(period_id TEXT,started_at TEXT,ended_at"
                        + " TEXT)");
            study.execSQL("CREATE TABLE study_countdown(period_id TEXT,duration_seconds INTEGER)");
            study.execSQL("INSERT INTO study_clock_period VALUES('one','owner','finished','')");
            study.execSQL(
                    "INSERT INTO study_clock_interval"
                        + " VALUES('one','2026-01-02T03:00:00+00:00','2026-01-02T03:12:00+00:00')");
            JSONObject prefs =
                    new JSONObject()
                            .put("owner", "owner")
                            .put("teacher", "老师")
                            .put("zone", "UTC")
                            .put(
                                    "digest",
                                    "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855");
            Files.write(
                    new File(runtime, "home-preferences.json").toPath(),
                    prefs.toString().getBytes("UTF-8"));
            expect(result(context), -1);
            grants.edit().putString("sessionHash", HASH).commit();
            expect(result(context), 720);
            main.execSQL("UPDATE sessions SET revoked_at='revoked'");
            expect(result(context), -1);
            main.execSQL("UPDATE sessions SET revoked_at=NULL");
            study.execSQL("UPDATE local_identity SET device_id='other'");
            expect(result(context), -1);
            study.execSQL("UPDATE local_identity SET device_id='device'");
            File importing = new File(base, "initial-import-pending.json");
            Files.write(importing.toPath(), new byte[0]);
            expect(result(context), -1);
            Files.delete(importing.toPath());
            File purge = new File(runtime, "purge-learning.sqlite3");
            Files.createDirectory(purge.toPath());
            File intent = new File(purge, "check.json");
            Files.write(intent.toPath(), "{\"status\":\"pending\"}".getBytes("UTF-8"));
            expect(result(context), -1);
            Files.delete(intent.toPath());
            expect(result(context), 720);
            main.execSQL("CREATE TABLE sync_identity(id TEXT)");
            expect(result(context), -1);
        } finally {
            grants.edit().clear().commit();
            deleteFixture(base);
        }
    }

    private static void deleteFixture(File f) throws Exception {
        File[] children = f.listFiles();
        if (children != null) for (File child : children) deleteFixture(child);
        Files.delete(f.toPath());
    }
}
