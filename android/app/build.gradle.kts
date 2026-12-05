import java.util.Properties

plugins {
    id("com.android.application") version "8.13.2"
    id("org.jetbrains.kotlin.android") version "2.2.21"
}

// 签名：INFOHUB_SIGNING_PROPERTIES 指向 keystore.properties（android/build.sh 会设），
// 没设就找 android/keystore.properties；旁边要有 infohub-release.jks。都不进仓库。
val signingFile = file(
    providers.environmentVariable("INFOHUB_SIGNING_PROPERTIES").orElse(
        rootProject.file("keystore.properties").path
    ).get()
)

// 默认服务器地址：gradle 属性 / 环境变量 INFOHUB_SERVER_URL，或 android/local.properties 里的
// infohub.serverUrl。都没有就是空串：App 第一次打开时请用户填。
val localProperties = Properties().apply {
    rootProject.file("local.properties").takeIf { it.isFile }?.inputStream()?.use { load(it) }
}
val defaultServerUrl: String = (
    providers.gradleProperty("INFOHUB_SERVER_URL").orNull?.takeIf { it.isNotBlank() }
        ?: providers.environmentVariable("INFOHUB_SERVER_URL").orNull?.takeIf { it.isNotBlank() }
        ?: localProperties.getProperty("infohub.serverUrl")?.takeIf { it.isNotBlank() }
        // oss:private-begin
        ?: "https://infohub.203.0.113.10.sslip.io/"
        // oss:private-end
        ?: ""
    ).trim()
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
        buildConfigField(
            "String", "DEFAULT_SERVER_URL",
            "\"" + defaultServerUrl.replace("\\", "\\\\").replace("\"", "\\\"") + "\""
        )
    }

    buildFeatures {
        buildConfig = true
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
