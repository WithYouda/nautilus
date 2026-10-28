plugins {
    id("com.android.application")
    id("com.chaquo.python")
}
repositories { google(); mavenCentral() }
android {
    namespace = "com.nautilus.pythonprobe"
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
                listOf("fastapi==0.141.1", "pydantic==2.13.4", "pydantic-core==2.46.4", "httpx==0.28.1", "cryptography==50.0.0", "quickjs==1.19.4", "pypdf==6.19.0", "Pillow==12.3.0", "pypdfium2==5.13.0", "rfc8785==0.1.4", "cffi==2.1.0", "uvicorn==0.52.0", "websockets==17.0", "tzdata==2026.6").forEach { install(it) }
            }
        }
    }
    sourceSets.getByName("main") { srcDir(layout.buildDirectory.dir("business-python")) }
}
val copyBusiness by tasks.registering(Sync::class) {
    from("../../../backend/app") { into("app"); include("**/*.py", "**/*.sql", "**/*.json") }
    from("../../../scripts/mock-openai-provider.py") { rename { "probe_provider.py" } }
    into(layout.buildDirectory.dir("business-python"))
}
tasks.named("preBuild") { dependsOn(copyBusiness) }
tasks.configureEach { if (name.startsWith("merge") && name.endsWith("PythonSources")) dependsOn(copyBusiness) }
