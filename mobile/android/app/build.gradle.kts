import java.util.Properties
import java.io.FileInputStream

plugins {
    id("com.android.application")
    // The Flutter Gradle Plugin must be applied after the Android and Kotlin Gradle plugins.
    id("dev.flutter.flutter-gradle-plugin")
}

val keystoreProperties = Properties()
val keystorePropertiesFile = rootProject.file("key.properties")
if (keystorePropertiesFile.exists()) {
    keystoreProperties.load(FileInputStream(keystorePropertiesFile))
}

android {
    signingConfigs {
        create("release") {
            if (keystorePropertiesFile.exists()) {
                keyAlias = keystoreProperties["keyAlias"] as String
                keyPassword = keystoreProperties["keyPassword"] as String
                storeFile = file(keystoreProperties["storeFile"] as String)
                storePassword = keystoreProperties["storePassword"] as String
            }
        }
    }
    namespace = "io.github.yadavrkpacheriya.network_doctor"
    // flutter_local_notifications v19+ (and androidx.core 1.19) require compiling against SDK 37; Flutter's
    // default compileSdkVersion lagged at 36, so pin 37 explicitly (max of the two to be safe).
    compileSdk = maxOf(flutter.compileSdkVersion, 37)
    ndkVersion = flutter.ndkVersion

    compileOptions {
        // Required by flutter_local_notifications (v19+) so its use of newer Java APIs works on older Android.
        isCoreLibraryDesugaringEnabled = true
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }

    defaultConfig {
        applicationId = "com.pacheriya.networkdoctor"
        // You can update the following values to match your application needs.
        // For more information, see: https://flutter.dev/to/review-gradle-config.
        minSdk = flutter.minSdkVersion
        targetSdk = flutter.targetSdkVersion
        // Uses the version code from pubspec.yaml. When using split APKs, 1000 * ABI_VERSION
        // is added automatically by Flutter. (https://developer.android.com/studio/build/configure-apk-splits#configure-APK-versions)
        // You can force using the value of versionCode by specifying the `-P force-version-code-ignoring-abi=true`
        // flag during build.
        versionCode = flutter.versionCode
        versionName = flutter.versionName
        // flutter_local_notifications 19.x with desugaring can exceed the 64k method limit on older devices.
        multiDexEnabled = true
        // Google Play forbids an app downloading & installing its own APK (REQUEST_INSTALL_PACKAGES) outside
        // Play. So the Play bundle build (CI sets ND_PLAY=1) strips that permission via this manifest
        // placeholder - Play updates the app itself. The sideloaded / office-pushed APK keeps it, so its
        // built-in "Update now" installer still works (Rakesh, 15 Dec).
        val playBuild = System.getenv("ND_PLAY") == "1"
        manifestPlaceholders["installPackagesNode"] = if (playBuild) "remove" else "merge"
    }

    buildTypes {
        release {
            // TODO: Add your own signing config for the release build.
            // Signing with the debug keys for now, so `flutter run --release` works.
            signingConfig = if (keystorePropertiesFile.exists()) signingConfigs.getByName("release") else signingConfigs.getByName("debug")
        }
    }

    // Compress the native libraries inside the APK: a much smaller download.
    packaging {
        jniLibs {
            useLegacyPackaging = true
        }
    }
}

kotlin {
    compilerOptions {
        jvmTarget = org.jetbrains.kotlin.gradle.dsl.JvmTarget.JVM_17
    }
}

flutter {
    source = "../.."
}

dependencies {
    // Core library desugaring runtime - required when isCoreLibraryDesugaringEnabled is on (for
    // flutter_local_notifications). Version per the plugin's setup docs.
    coreLibraryDesugaring("com.android.tools:desugar_jdk_libs:2.1.4")
}
