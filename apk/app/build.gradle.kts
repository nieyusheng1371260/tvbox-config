plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
}

android {
    namespace = "com.oldwhh.voicefind"
    compileSdk = 34

    defaultConfig {
        applicationId = "com.oldwhh.voicefind"
        minSdk = 24
        targetSdk = 34
        // nys: 版本号上调，便于和旧包区分
        versionCode = 14
        versionName = "1.13-nys"
    }

    // nys: 新增签名配置，产出可直接安装的 release 包
    signingConfigs {
        create("nys") {
            storeFile = file("../nys.keystore")
            storePassword = "nys123456"
            keyAlias = "nys"
            keyPassword = "nys123456"
        }
    }

    buildTypes {
        release {
            isMinifyEnabled = false
            signingConfig = signingConfigs.getByName("nys")
        }
        debug {
            signingConfig = signingConfigs.getByName("nys")
        }
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
    kotlinOptions { jvmTarget = "17" }
    buildFeatures { viewBinding = true }

    lint {
        abortOnError = false
        checkReleaseBuilds = false
    }
}

dependencies {
    implementation("androidx.core:core-ktx:1.13.1")
    implementation("androidx.appcompat:appcompat:1.7.0")
    implementation("com.google.android.material:material:1.12.0")
    implementation("androidx.constraintlayout:constraintlayout:2.1.4")
    implementation("androidx.viewpager2:viewpager2:1.1.0")
    implementation("org.jetbrains.kotlinx:kotlinx-coroutines-android:1.8.1")
    implementation("com.squareup.okhttp3:okhttp:4.12.0")
}
