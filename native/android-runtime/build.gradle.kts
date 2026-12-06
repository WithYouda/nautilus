plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.plugin.compose")
    id("com.chaquo.python")
}
dependencies {
    implementation("androidx.webkit:webkit:1.14.0")
    implementation(project(":compose-ui"))
}
repositories {
    maven { url = uri(System.getProperty("user.home") + "/.local/share/nautilus-toolchains/maven-http-cache/google") }
    maven { url = uri(System.getProperty("user.home") + "/.local/share/nautilus-toolchains/maven-http-cache/central") }
    google()
    mavenCentral()
}
android {
    namespace = "com.nautilus.runtime"
    buildFeatures { compose = true }
    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
    // Older builds can leave both outputs under shared-assets on incremental builds.
    androidResources.ignoreAssetsPatterns.addAll(listOf("web", "sync-inventory.js"))
    compileSdk = 37
    defaultConfig {
        applicationId = "com.nautilus.homepreview"
        minSdk = 26
        testInstrumentationRunner = "com.nautilus.runtime.HarnessRecoveryCheck"
        targetSdk = 35
        versionCode = 104
        versionName = "2026.12.06.104"
        ndk { abiFilters += (providers.gradleProperty("runtimeAbi").orNull ?: "arm64-v8a").split(",") }
    }
    signingConfigs {
        create("existing") {
            storeFile = file(System.getProperty("user.home") + "/.android/debug.keystore")
            storePassword = "android"
            keyAlias = "androiddebugkey"
            keyPassword = "android"
        }
    }
    buildTypes {
        getByName("debug") { applicationIdSuffix = providers.gradleProperty("runtimeCheckSuffix").orNull ?: ".independentcheck"; isDebuggable = true }
        getByName("release") { isDebuggable = false; signingConfig = signingConfigs.getByName("existing") }
    }
    sourceSets.getByName("main") {
        java.srcDir(layout.buildDirectory.dir("host-java").get().asFile)
        assets.srcDir(layout.buildDirectory.dir("shared-assets").get().asFile)
        jniLibs.srcDir(layout.buildDirectory.dir("sync-libs").get().asFile)
        jniLibs.srcDir(layout.buildDirectory.dir("harness-libs").get().asFile)
        assets.srcDir(layout.buildDirectory.dir("harness-license-assets").get().asFile)
    }
    packaging { jniLibs.useLegacyPackaging = true }
}
chaquopy {
    defaultConfig {
        version = "3.13"
        extractPackages("app", "pypdfium2_raw")
        buildPython(System.getenv("NAUTILUS_BUILD_PYTHON") ?: "python3.13")
        pip {
            options("--find-links", rootProject.file("../../tmp/nautilus-s5-python-probe/wheels").absolutePath)
            rootProject.file("python-requirements.txt").readLines().filter { it.isNotBlank() }.forEach { install(it) }
        }
    }
    sourceSets.getByName("main") { srcDir(layout.buildDirectory.dir("business-python")) }
}
val copyHost by tasks.registering(Sync::class) {
    from("../python-probe/app/src/main/java") {
        include("**/NativeLearningHome.java", "**/HomeReadModel.java", "**/StudyClockAlarm.java", "**/LocalAppActivity.java", "**/NativeVoiceInput.java", "**/LocalRuntimeService.java", "**/ProtectedCredentials.java", "**/DeviceDraftStore.java", "**/SyncPlatform.java", "**/SafVaultAccess.java", "**/PyodideExecutor.java", "**/SearchScriptExecutor.java", "**/LegacyBrowserState.java", "**/FileExport.java", "**/FileSelection.java", "**/FernetStore.java", "**/WarmHarnessPool.java", "**/NativeFastApi.java", "**/NativeGatewayServer.java")
    }
    into(layout.buildDirectory.dir("host-java"))
}
val readingFontAssets = layout.buildDirectory.dir("reading-fonts-assets")
val prepareReadingFonts by tasks.registering(Exec::class) {
    inputs.dir("../../frontend/public/reading-fonts")
    inputs.file("scripts/unpack-reading-fonts.py")
    outputs.dir(readingFontAssets)
    outputs.cacheIf { true }
    commandLine("python3", file("scripts/unpack-reading-fonts.py"), readingFontAssets.get().asFile)
}
android.sourceSets.getByName("main").assets.srcDir(readingFontAssets.get().asFile)
tasks.named("preBuild") { dependsOn(prepareReadingFonts) }

val checkerAssets = layout.buildDirectory.dir("checker-assets")
val prepareCheckerAssets by tasks.registering(Exec::class) {
    val frontend = rootProject.file("../../frontend")
    inputs.dir(frontend.resolve("src"))
    inputs.dir(frontend.resolve("scripts/artifact-check"))
    inputs.file(frontend.resolve("package-lock.json"))
    outputs.dir(checkerAssets)
    commandLine("node", frontend.resolve("scripts/artifact-check/pack-android.mjs"), checkerAssets.get().asFile)
}
android.sourceSets.getByName("main").assets.srcDir(checkerAssets.get().asFile)
tasks.named("preBuild") { dependsOn(prepareCheckerAssets) }

val repairTestAssets = layout.buildDirectory.dir("artifact-repair-test-assets")
val copyRepairFixture by tasks.registering(Copy::class) {
    from(rootProject.file("../../experiments/harness-headless/evaluation/n08-broken-curve.json"))
    into(repairTestAssets)
}
android.sourceSets.getByName("androidTest").assets.srcDir(repairTestAssets.get().asFile)
tasks.matching { it.name == "mergeDebugAndroidTestAssets" }.configureEach { dependsOn(copyRepairFixture) }

val coreRoot = rootProject.file("../../experiments/harness-headless")
val prepareHarness by tasks.registering(Exec::class) {
    val abis = (providers.gradleProperty("runtimeAbi").orNull ?: "arm64-v8a").split(",")
    inputs.property("abis", abis)
    inputs.files(coreRoot.resolve("package.json"), coreRoot.resolve("package-lock.json"), coreRoot.resolve("bridge.mjs"), coreRoot.resolve("persistence.mjs"),
        coreRoot.resolve("android/prepare.py"), coreRoot.resolve("android/src/main/cpp/runner.cpp"))
    outputs.dirs(layout.buildDirectory.dir("harness-code"), layout.buildDirectory.dir("harness-notices"))
    for (abi in abis) outputs.dir(layout.buildDirectory.dir("harness-libs/$abi"))
    commandLine(listOf("python3", coreRoot.resolve("android/prepare.py").absolutePath, "--app") + abis.flatMap { listOf("--abi", it) })
}
val copyHarnessNotices by tasks.registering(Sync::class) {
    dependsOn(prepareHarness)
    from(layout.buildDirectory.dir("harness-notices"))
    into(layout.buildDirectory.dir("harness-license-assets/licenses/harness"))
}
// Node's dependency tree is installed once per APK update, outside Python's
// import path. Chaquopy otherwise walks these files on every process launch.
val packageHarness by tasks.registering(Zip::class) {
    dependsOn(prepareHarness)
    from(layout.buildDirectory.dir("harness-code"))
    destinationDirectory.set(layout.buildDirectory.dir("harness-assets"))
    archiveFileName.set("harness-core.zip")
}
android.sourceSets.getByName("main").assets.srcDir(layout.buildDirectory.dir("harness-assets").get().asFile)
tasks.named("preBuild") { dependsOn(packageHarness) }
val copyBusiness by tasks.registering(Sync::class) {
    from("../../backend/app") { into("app"); include("**/*.py", "**/*.sql", "**/*.json", "pyodide_assets/*.html", "pyodide_assets/*.js", "search_wasm_assets/*.html", "search_wasm_assets/*.js") }
    from("../../contracts/sync-v3/registry.json") { into("app"); rename { "sync-registry.json" } }
    from("../python-probe/app/src/main/python/local_runtime.py")
    from("../python-probe/app/src/main/python/android_vault.py")
    from("../python-probe/app/src/main/python/android_artifact_view.py")
    into(layout.buildDirectory.dir("business-python"))
}
val copyGenerativeLibraries by tasks.registering(Sync::class) {
    val libraries = setOf("three.js", "orbit-controls.js", "d3.js", "chart-js.js", "gsap.js")
    from("../../frontend/public/generative-libraries") { include(libraries) }
    into(layout.buildDirectory.dir("shared-assets/generative-libraries"))
    doFirst { require(source.files.map { it.name }.toSet() == libraries) { "Missing offline generative libraries." } }
}
val copyPyodide by tasks.registering(Sync::class) {
    from("../../tmp/nautilus-pyodide-probe/runtime")
    into(layout.buildDirectory.dir("shared-assets/pyodide"))
    doFirst { require(source.files.any { it.name == "pyodide.asm.wasm" }) { "Download the pinned Pyodide runtime first." } }
}
val copySearch by tasks.registering(Sync::class) {
    from("../../tmp/nautilus-search-runtime")
    include("quickjs.js", "LICENSE.txt", "runtime-manifest.json")
    into(layout.buildDirectory.dir("shared-assets/search-runtime"))
    doFirst { require(source.files.any { it.name == "quickjs.js" }) { "Build the pinned search runtime first." } }
}
tasks.named("preBuild") { dependsOn(copyHost, copyBusiness, copyGenerativeLibraries, copyPyodide, copySearch, copyHarnessNotices) }
tasks.configureEach {
    if (name.startsWith("merge") && name.endsWith("PythonSources")) dependsOn(copyBusiness)
    if (name.startsWith("compile") && (name.endsWith("JavaWithJavac") || name.endsWith("Kotlin"))) dependsOn(copyHost)
}
