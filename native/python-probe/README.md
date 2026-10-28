# Android Python feasibility check

This is an independent debug-only check application (`com.nautilus.pythonprobe`). It does not update `com.nautilus.homepreview`, import real databases, connect old pairings, or contain real model credentials. Its synthetic model runs inside Android. The product screens are the existing React build, and the business sources are copied unchanged from `backend/app` during the build.

## Verified scope — 2026-10-29

The separate Android x86_64 emulator was exercised with both x86_64 and ARM64-only APKs. ARM64 runs through the emulator native bridge, not on a physical ARM phone. This is not Xiaomi 13 acceptance, a production package, or completed S5.

- Chaquopy 17.2.0 / CPython 3.13.16 starts; SQLite JSON1/FTS5 and asyncio work.
- Current main/learning databases initialize through 010/056 (10 and 46 migration records), foreign-key checks pass, and local identity survives reopening.
- Actual Android calls pass Pydantic validation/rejection, Fernet roundtrip and damaged-ciphertext rejection, PNG/JPEG/WebP processing, PDF rendering through existing material functions, QuickJS evaluation, Asia/Shanghai timezone and synchronization canonical encoding.
- The real FastAPI application and bundled React UI run on device loopback. The existing HTTP/SSE model client talks to a synthetic model also inside Android. UI submission produces an answer, generated title and persisted conversation.
- After stopping/restarting only this check package, the same message IDs/content and teacher preference remain; the home screen resumes the saved conversation. The page has no horizontal overflow in the emulator. The lead viewed the rendered conversation.
- A second ARM64-only APK passes the same native dependency calls, SQLite JSON1/FTS5/foreign-key and identity checks, and isolated calculation/permission checks under the emulator native bridge. The ARM64 app also reads the previous conversation and device draft through the shared UI. New results record the actual `aarch64-linux-android` Python ABI and check time; APK and wheel ELF architecture checks pass.
- Device-local input text now persists for ordinary/teacher conversations and unnamed entries, separated by identity and conversation. Three focused browser journeys cover reopening/switching, unnamed-to-created transition, accepted-but-lost replies, reuse of an unaccepted request key, and preserving user input during an automatic opening prompt; an Android process restart also restores the draft. No draft is converted to a message or synced.
- The isolated service uses a separate UID. Direct Chaquopy startup fails because its AndroidPlatform requires unavailable SharedPreferences/UserManager. The alternative JNI path freezes packaged pure-Python stdlib into a library: Python computes 42 while parent-private file access, network socket creation and parent keystore access remain denied. The parent marker and synthetic key were confirmed present. This only proves startup and the tested isolation boundaries.

No existing trial service, real database, original app, signing key or pairing was changed. The unchanged S1–S4 and earlier baseline checks were not rerun.

## Build inputs and local reproduction

The build is currently a local feasibility harness, not a clean-machine distribution pipeline. Generated wheels, CPython headers, native libraries and React assets live outside Git. Existing local inputs are under `tmp/nautilus-s5-python-probe/`; build results and device evidence are there as well. Do not substitute desktop wheels for Android wheels.

Toolchain used: JDK 21, Gradle 9.6.1, Android Gradle Plugin 9.3.1, compile SDK 37, target SDK 35, NDK 27.3.13750724, Chaquopy 17.2.0. Set `JAVA_HOME`, `ANDROID_HOME`, and `NAUTILUS_BUILD_PYTHON` for the local toolchain. The default ABI is deliberately x86_64; the ARM64 check build uses `-PprobeAbi=arm64-v8a`.

Custom Android wheels used:

| Package | Version | Build constraint established by this check |
| --- | --- | --- |
| pydantic-core | 2.46.4 | Android CPython 3.13 / Rust build |
| cryptography | 50.0.0 | Android headers and explicit `libpython3.13` linkage; omission fails at runtime |
| cffi | 2.1.0 | Android libffi |
| Pillow | 12.3.0 | Android JPEG/WebP libraries; actual image decode/render checked |
| quickjs | 1.19.4 | Android native extension |
| pypdfium2 | 5.13.0 | Android PDFium library; actual PDF rendering checked |

The complete Python dependency versions are pinned in `app/build.gradle.kts`. Local wheel rebuilding used cibuildwheel's Android handler and downloaded CPython 3.13 host/target bundles; the temporary launcher reuses the downloaded host interpreter. The committed `build-dependencies.py --abi arm64-v8a` preserves the JPEG/WebP/libffi build commands. `build-wheel.py` reuses a host interpreter through `NAUTILUS_BUILD_PYTHON` and adds target include/library directories from `NAUTILUS_ANDROID_DEPENDENCIES` after cibuildwheel Android setup, which otherwise overwrites the linker flags. ARM64 wheels are built; a clean-machine distribution pipeline still needs production packaging work.

From the repository root, with the above local wheels available:

```sh
(cd frontend && npx vite build --outDir ../native/python-probe/app/build/shared-assets/web)
gradle -p native/python-probe -PprobeAbi=x86_64 -PfullDependencies=true :app:assembleDebug
python3 native/python-probe/build-native-probe.py
gradle -p native/python-probe -PprobeAbi=x86_64 -PfullDependencies=true :app:assembleDebug
```

The first APK supplies the packaged stdlib and libpython to `build-native-probe.py`; the second embeds the isolated interpreter library. For ARM64 use `-PprobeAbi=arm64-v8a` for Gradle and `--abi arm64-v8a` for `build-native-probe.py`. The script uses the matching local cibuildwheel CPython header archive documented in its source. Both Gradle invocations may reuse existing artifacts. Build/cache output must not be committed.

Install only on the designated independent check emulator, using its explicit serial. Run `.ProbeActivity` first for the baseline; `--ez native_python true` runs the isolated interpreter check, and `--ez dependencies true` exercises dependencies. `.LocalAppActivity` opens the on-device business/UI harness. When switching check modes, use `am start -S` with this check package so Android invokes `onCreate` with the new flags. Never use this command against the original app. The check results are in the check package's private `files/probe-result.json`. Reusing this file across checks preserves earlier results; each section has its own verification time and must not be described as a fresh full-suite run.

## Remaining boundaries

- ARM64 compilation and emulator-native-bridge execution pass; physical ARM64/Xiaomi 13 performance and real provider/network behavior remain unverified. The debug x86_64 APK is about 72 MiB, not a release size estimate.
- Ordinary/teacher input text and unresolved submission metadata persist locally. Question-discussion drafts, unsent edit dialogs and complete attachment-composer restoration still need their own coverage. The original app's pending draft was left untouched throughout.
- The emulator initially supplied `+00:00` as its timezone name, rejected by the existing home APIs. Setting this check emulator to Asia/Shanghai restored the home queries; general offset-timezone compatibility is not fixed.
- The JNI proof executes a fixed calculation only. Arbitrary code execution, scientific packages, IPC/output bounds, resource limits, timeout/cancellation and process cleanup are unfinished. Do not expose it as the product's Run Python action.
- Business credentials still use the existing application-private storage; the separate keystore probe does not prove production credential integration.
- The localhost host/session handoff is a debug harness, with exported check activities and WebView debugging. Background lifecycle, secure production host, file chooser/SAF, custom search scripts, V3 host wiring and original-app upgrade remain S5 work.
- The log reports unavailable OpenSSL legacy algorithms; the current Fernet path passes, broader legacy compatibility is unverified.

On 2026-10-29, after reviewing the feasibility evidence and limitations, the owner approved reusing the Python business implementation while retaining Rust V3 transport and the shared React UI. The Android plan records this decision; S5 remains in progress.
