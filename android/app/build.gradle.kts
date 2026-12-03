import java.util.Properties

plugins {
    id("com.android.application") version "8.13.2"
    id("org.jetbrains.kotlin.android") version "2.2.21"
}

val signingFile = file(
    providers.environmentVariable("INFOHUB_SIGNING_PROPERTIES").orElse(
        "/home/user/Project/Store/infohub/android-keystore/keystore.properties"
    ).get()
)
val releaseProperties = Properties()
if (signingFile.isFile) {
    signingFile.inputStream().use { releaseProperties.load(it) }
}

android {
    namespace = "io.infohub.reader"
    compileSdk = 36
    buildToolsVersion = "36.0.0"

    defaultConfig {
        applicationId = "io.infohub.reader"
        minSdk = 26
        targetSdk = 36
        versionCode = 2
        versionName = "1.1.0"
    }

    signingConfigs {
        if (signingFile.isFile) {
            create("release") {
                storeFile = signingFile.parentFile.resolve("infohub-release.jks")
                storeType = "JKS"
                storePassword = releaseProperties.getProperty("storePassword")
                keyAlias = "infohub"
                keyPassword = releaseProperties.getProperty("keyPassword")
            }
        }
    }

    buildTypes {
        release {
            signingConfig = signingConfigs.findByName("release")
            isMinifyEnabled = true
            isShrinkResources = true
            proguardFiles(getDefaultProguardFile("proguard-android-optimize.txt"))
        }
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
}

kotlin {
    jvmToolchain(17)
}

dependencies {
    implementation("androidx.activity:activity-ktx:1.10.1")
}
