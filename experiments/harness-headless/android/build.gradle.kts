plugins { id("com.android.application") version "9.3.1" }

repositories {
    maven { url = uri(System.getProperty("user.home") + "/.local/share/nautilus-toolchains/maven-http-cache/google") }
    maven { url = uri(System.getProperty("user.home") + "/.local/share/nautilus-toolchains/maven-http-cache/central") }
    google()
    mavenCentral()
}

val probeAbi = providers.gradleProperty("probeAbi").orNull ?: "x86_64"
android {
    namespace = "com.nautilus.harnesscheck"
    compileSdk = 37
    defaultConfig {
        applicationId = "com.nautilus.harnesscheck"
        minSdk = 26
        targetSdk = 35
        versionCode = 1
        versionName = "H1-core-spike"
        ndk { abiFilters += probeAbi }
    }
    sourceSets.getByName("main") {
        jniLibs.srcDir(layout.buildDirectory.dir("probe-libs").get().asFile)
        assets.srcDir(layout.buildDirectory.dir("probe-assets").get().asFile)
    }
    packaging { jniLibs.useLegacyPackaging = true }
    buildTypes { getByName("debug") { isDebuggable = true } }
}

tasks.named("preBuild") {
    doFirst {
        for (name in listOf("libnode.so", "libc++_shared.so", "libharness_probe.so", "libharness_runner.so")) {
            check(layout.buildDirectory.file("probe-libs/$probeAbi/$name").get().asFile.isFile) {
                "Run prepare.py --abi $probeAbi before building the probe"
            }
        }
        check(layout.buildDirectory.file("probe-assets/headless.zip").get().asFile.isFile) {
            "The headless core packages are missing; run prepare.py first"
        }
    }
}
