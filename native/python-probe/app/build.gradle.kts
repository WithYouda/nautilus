plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.plugin.compose")
    id("com.chaquo.python")
}
dependencies {
    implementation("androidx.webkit:webkit:1.14.0")
    implementation(project(":compose-ui"))
}
repositories { google(); mavenCentral() }
android {
    sourceSets.getByName("main").kotlin.srcDir("../../android-runtime/src/main/kotlin")
    namespace = "com.nautilus.pythonprobe"
    buildFeatures { compose = true }
    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
    compileSdk = 37
    defaultConfig {
        applicationId = "com.nautilus.pythonprobe"
        minSdk = 26
        targetSdk = 35
        versionCode = 1
        versionName = "S5-probe"
        ndk { abiFilters += (providers.gradleProperty("probeAbi").orNull ?: "x86_64").split(",") }
    }
    sourceSets.getByName("main") { jniLibs.srcDir(layout.buildDirectory.dir("native-probe/jniLibs").get().asFile); assets.srcDir(layout.buildDirectory.dir("shared-assets").get().asFile) }
    packaging { jniLibs.useLegacyPackaging = true }
    sourceSets.getByName("main") { jniLibs.srcDir("../../android-runtime/build/sync-libs") }
    buildTypes { getByName("debug") { isDebuggable = true } }
}
chaquopy {
    defaultConfig {
        version = "3.13"
        extractPackages("app", "pypdfium2_raw")
        buildPython(System.getenv("NAUTILUS_BUILD_PYTHON") ?: "python3.13")
        if (providers.gradleProperty("fullDependencies").orNull == "true") {
            pip {
                options("--find-links", rootProject.file("../../tmp/nautilus-s5-python-probe/wheels").absolutePath)
                rootProject.file("python-requirements.txt").readLines().filter { it.isNotBlank() }.forEach { install(it) }
            }
        }
    }
    sourceSets.getByName("main") { srcDir(layout.buildDirectory.dir("business-python")) }
}
val copyBusiness by tasks.registering(Sync::class) {
    from("../../../backend/app") { into("app"); include("**/*.py", "**/*.sql", "**/*.json", "pyodide_assets/*.html", "pyodide_assets/*.js", "search_wasm_assets/*.html", "search_wasm_assets/*.js") }
    from("../../../contracts/sync-v3/registry.json") { into("app"); rename { "sync-registry.json" } }
    from("../../../scripts/mock-openai-provider.py") { rename { "probe_provider.py" } }
    into(layout.buildDirectory.dir("business-python"))
}
val copyPyodide by tasks.registering(Sync::class) {
    from("../../../tmp/nautilus-pyodide-probe/runtime")
    into(layout.buildDirectory.dir("shared-assets/pyodide"))
}
val copySearch by tasks.registering(Sync::class) {
    from("../../../tmp/nautilus-search-runtime")
    include("quickjs.js", "LICENSE.txt", "runtime-manifest.json")
    into(layout.buildDirectory.dir("shared-assets/search-runtime"))
}
tasks.named("preBuild") { dependsOn(copyBusiness, copyPyodide, copySearch) }
tasks.configureEach { if (name.startsWith("merge") && name.endsWith("PythonSources")) dependsOn(copyBusiness) }
