pluginManagement {
    repositories {
        maven { url = uri(System.getProperty("user.home") + "/.local/share/nautilus-toolchains/maven-http-cache/google") }
        maven { url = uri(System.getProperty("user.home") + "/.local/share/nautilus-toolchains/maven-http-cache/central") }
        google()
        mavenCentral()
        gradlePluginPortal()
    }
}
rootProject.name = "NautilusPythonProbe"
include(":app")
include(":runtime")
project(":runtime").projectDir = file("../android-runtime")
