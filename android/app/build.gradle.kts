plugins { id("com.android.application"); id("org.jetbrains.kotlin.android") }

android { namespace = "ai.arena.ada"; compileSdk = 35
    defaultConfig { applicationId = "ai.arena.ada"; minSdk = 26; targetSdk = 35; versionCode = 1; versionName = "1.0" }
}
