package com.nautilus.pythonprobe;

import android.util.Base64;
import java.io.File;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.security.MessageDigest;
import java.util.Arrays;
import java.util.Collections;
import java.util.HashMap;
import java.util.Iterator;
import java.util.Map;
import javax.crypto.Cipher;
import javax.crypto.Mac;
import javax.crypto.spec.IvParameterSpec;
import javax.crypto.spec.SecretKeySpec;
import org.json.JSONObject;

/** Read-only Fernet reader matching backend/app/credentials.py without logging secrets. */
final class FernetStore {
    private static final Object LOCK = new Object();
    private static String cachedDir;
    private static byte[] cachedKey;
    private static String cachedSecretsPath;
    private static long cachedSize = -1;
    private static long cachedMtime = -1;
    private static Map<String, String> cachedEntries = Collections.emptyMap();

    private FernetStore() {}

    static Map<String, String> readAll(File credentialsDir) throws Exception {
        File canonicalDir = credentialsDir.getCanonicalFile();
        File secretsFile = new File(canonicalDir, "secrets.enc");
        if (!secretsFile.isFile()) return Collections.emptyMap();
        long size = secretsFile.length();
        long mtime = secretsFile.lastModified();
        String path = secretsFile.getPath();
        synchronized (LOCK) {
            if (path.equals(cachedSecretsPath) && size == cachedSize && mtime == cachedMtime) {
                return cachedEntries;
            }
        }
        byte[] fernetKey = loadKey(canonicalDir);
        byte[] tokenBytes = Files.readAllBytes(secretsFile.toPath());
        String plaintext = decryptFernet(fernetKey, tokenBytes);
        JSONObject parsed = new JSONObject(plaintext);
        Map<String, String> map = new HashMap<>();
        Iterator<String> keys = parsed.keys();
        while (keys.hasNext()) {
            String key = keys.next();
            Object value = parsed.opt(key);
            if (value instanceof String) map.put(key, (String) value);
        }
        Map<String, String> frozen = Collections.unmodifiableMap(map);
        synchronized (LOCK) {
            cachedSecretsPath = path;
            cachedSize = size;
            cachedMtime = mtime;
            cachedEntries = frozen;
        }
        return frozen;
    }

    static String get(File credentialsDir, String key) throws Exception {
        return readAll(credentialsDir).get(key);
    }

    static String maskSecret(String secret) {
        if (secret == null || secret.isEmpty()) return "";
        int len = secret.length();
        if (len < 8) return "****";
        return "****" + secret.substring(len - 4);
    }

    private static byte[] loadKey(File canonicalDir) throws Exception {
        String dirPath = canonicalDir.getPath();
        synchronized (LOCK) {
            if (dirPath.equals(cachedDir) && cachedKey != null) return cachedKey;
        }
        byte[] raw = ProtectedCredentials.load(canonicalDir);
        byte[] decoded = Base64.decode(raw, Base64.URL_SAFE);
        if (decoded.length != 32) throw new IllegalStateException("Invalid credential key length");
        synchronized (LOCK) {
            cachedDir = dirPath;
            cachedKey = decoded;
        }
        return decoded;
    }

    private static String decryptFernet(byte[] key32, byte[] tokenFileBytes) throws Exception {
        String tokenStr = new String(tokenFileBytes, StandardCharsets.US_ASCII).trim();
        byte[] token = Base64.decode(tokenStr, Base64.URL_SAFE);
        // Version (1) + timestamp (8) + IV (16) + min 1 AES block (16) + HMAC (32) = 73 bytes
        if (token.length < 73 || (token[0] & 0xff) != 0x80) {
            throw new SecurityException("Invalid Fernet token");
        }
        int macStart = token.length - 32;
        byte[] signingKey = Arrays.copyOfRange(key32, 0, 16);
        byte[] encryptionKey = Arrays.copyOfRange(key32, 16, 32);
        Mac hmac = Mac.getInstance("HmacSHA256");
        hmac.init(new SecretKeySpec(signingKey, "HmacSHA256"));
        hmac.update(token, 0, macStart);
        byte[] expectedMac = hmac.doFinal();
        byte[] actualMac = Arrays.copyOfRange(token, macStart, token.length);
        if (!MessageDigest.isEqual(expectedMac, actualMac)) {
            throw new SecurityException("Fernet HMAC verification failed");
        }
        byte[] iv = Arrays.copyOfRange(token, 9, 25);
        int cipherLen = macStart - 25;
        if (cipherLen <= 0 || (cipherLen % 16) != 0) {
            throw new SecurityException("Invalid Fernet ciphertext length");
        }
        Cipher cipher = Cipher.getInstance("AES/CBC/PKCS5Padding");
        cipher.init(Cipher.DECRYPT_MODE, new SecretKeySpec(encryptionKey, "AES"), new IvParameterSpec(iv));
        byte[] plain = cipher.doFinal(token, 25, cipherLen);
        return new String(plain, StandardCharsets.UTF_8);
    }
}
