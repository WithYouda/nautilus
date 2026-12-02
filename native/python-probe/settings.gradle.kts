pluginManagement {
    repositories {
        maven { url = uri(System.getProperty("user.home") + "/.local/share/nautilus-toolchains/maven-http-cache/google") }
        maven { url = uri(System.getProperty("user.home") + "/.local/share/nautilus-toolchains/maven-http-cache/central") }
        google()
        mavenCentral()
        gradlePluginPortal()
    }
}
dependencyResolutionManagement {
    repositoriesMode.set(RepositoriesMode.PREFER_SETTINGS)
    repositories {
        val cache = file(System.getProperty("user.home") + "/.local/share/nautilus-toolchains/maven-http-cache")
        maven { url = uri(cache.resolve("google")) }
        maven { url = uri(cache.resolve("central")) }
        google()
        mavenCentral()
    }
}
rootProject.name = "NautilusPythonProbe"
include(":app")
include(":runtime")
project(":runtime").projectDir = file("../android-runtime")
include(":compose-ui")
project(":compose-ui").projectDir = file("../android-compose")
