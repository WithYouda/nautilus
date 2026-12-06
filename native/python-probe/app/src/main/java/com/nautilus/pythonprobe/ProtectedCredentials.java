package com.nautilus.pythonprobe;

import android.security.keystore.KeyGenParameterSpec;
import android.security.keystore.KeyProperties;
import android.system.Os;
import android.util.Base64;
import java.io.File;
import java.nio.file.Files;
import java.nio.file.StandardCopyOption;
import java.security.KeyStore;
import java.security.SecureRandom;
import java.util.Arrays;
import javax.crypto.Cipher;
import javax.crypto.KeyGenerator;
import javax.crypto.SecretKey;
import javax.crypto.spec.GCMParameterSpec;

/** Host-only key wrapping. No WebView JavaScript interface exposes this class. */
final class ProtectedCredentials {
    private static final String ALIAS = "nautilus.local-runtime.credentials";

    private static SecretKey getOrCreateKey(boolean allowCreate) throws Exception {
        KeyStore store = KeyStore.getInstance("AndroidKeyStore");
        store.load(null);
        if (!store.containsAlias(ALIAS)) {
            if (!allowCreate) throw new IllegalStateException("本机凭据密钥不可用。");
            KeyGenerator generator = KeyGenerator.getInstance("AES", "AndroidKeyStore");
            generator.init(new KeyGenParameterSpec.Builder(ALIAS, KeyProperties.PURPOSE_ENCRYPT | KeyProperties.PURPOSE_DECRYPT)
                .setBlockModes(KeyProperties.BLOCK_MODE_GCM).setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE).build());
            generator.generateKey();
        }
        return (SecretKey) store.getKey(ALIAS, null);
    }

    static synchronized String wrapText(String plaintext) {
        if (plaintext == null || plaintext.isEmpty()) return "";
        try {
            SecretKey key = getOrCreateKey(true);
            Cipher cipher = Cipher.getInstance("AES/GCM/NoPadding");
            cipher.init(Cipher.ENCRYPT_MODE, key);
            byte[] encrypted = cipher.doFinal(plaintext.getBytes(java.nio.charset.StandardCharsets.UTF_8));
            byte[] iv = cipher.getIV();
            byte[] combined = new byte[iv.length + encrypted.length];
            System.arraycopy(iv, 0, combined, 0, iv.length);
            System.arraycopy(encrypted, 0, combined, iv.length, encrypted.length);
            return Base64.encodeToString(combined, Base64.NO_WRAP);
        } catch (Throwable ignored) {
            return "";
        }
    }

    static synchronized String unwrapText(String wrappedBase64) {
        if (wrappedBase64 == null || wrappedBase64.isEmpty()) return "";
        try {
            SecretKey key = getOrCreateKey(false);
            byte[] raw = decrypt(key, Base64.decode(wrappedBase64, Base64.NO_WRAP));
            return new String(raw, java.nio.charset.StandardCharsets.UTF_8);
        } catch (Throwable ignored) {
            return "";
        }
    }

    static synchronized byte[] load(File directory) throws Exception {
        File wrapped = new File(directory, "android-master.enc"), legacy = new File(directory, "master.key");
        SecretKey key = getOrCreateKey(!wrapped.exists());
        byte[] raw;
        if (wrapped.exists()) raw = decrypt(key, Files.readAllBytes(wrapped.toPath()));
        else {
            if (legacy.exists()) raw = Files.readAllBytes(legacy.toPath());
            else { byte[] random = new byte[32]; new SecureRandom().nextBytes(random); raw = Base64.encode(random, Base64.URL_SAFE | Base64.NO_WRAP); }
            if (Base64.decode(raw, Base64.URL_SAFE).length != 32) throw new IllegalStateException("本机凭据格式无效。");
            Cipher cipher = Cipher.getInstance("AES/GCM/NoPadding"); cipher.init(Cipher.ENCRYPT_MODE, key);
            byte[] encrypted = cipher.doFinal(raw), iv = cipher.getIV(), bytes = new byte[iv.length + encrypted.length];
            System.arraycopy(iv, 0, bytes, 0, iv.length); System.arraycopy(encrypted, 0, bytes, iv.length, encrypted.length);
            if (!Arrays.equals(raw, decrypt(key, bytes))) throw new IllegalStateException("本机凭据保护未完成。");
            File temp = File.createTempFile("wrapped-master-", ".tmp", directory);
            try {
                try (java.io.FileOutputStream out = new java.io.FileOutputStream(temp)) { out.write(bytes); out.getFD().sync(); }
                Os.chmod(temp.getAbsolutePath(), 0600);
                Files.move(temp.toPath(), wrapped.toPath(), StandardCopyOption.ATOMIC_MOVE);
                syncDirectory(directory);
            } finally { temp.delete(); }
        }
        // Migration is local to this application's credential directory. Verify the
        // protected copy before removing the old plaintext wrapping key.
        if (legacy.exists()) {
            if (!Arrays.equals(raw, Files.readAllBytes(legacy.toPath()))) throw new IllegalStateException("本机凭据迁移未完成。");
            Files.delete(legacy.toPath());
            syncDirectory(directory);
        }
        return raw;
    }
    private static void syncDirectory(File directory) throws Exception {
        java.io.FileDescriptor fd = Os.open(directory.getAbsolutePath(), android.system.OsConstants.O_RDONLY, 0);
        try { Os.fsync(fd); } finally { Os.close(fd); }
    }
    private static byte[] decrypt(SecretKey key, byte[] bytes) throws Exception {
        if (bytes.length < 28) throw new IllegalStateException("本机凭据文件无效。");
        Cipher cipher = Cipher.getInstance("AES/GCM/NoPadding");
        cipher.init(Cipher.DECRYPT_MODE, key, new GCMParameterSpec(128, Arrays.copyOf(bytes, 12)));
        return cipher.doFinal(bytes, 12, bytes.length - 12);
    }
}
