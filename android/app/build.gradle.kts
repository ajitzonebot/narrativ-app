import io.gitlab.arturbosch.detekt.Detekt
import java.util.Properties

plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
    id("org.jetbrains.kotlin.plugin.compose")
    id("org.jetbrains.kotlin.plugin.serialization")
    id("io.gitlab.arturbosch.detekt")
}

val vProps = Properties().apply { rootProject.file("version.properties").inputStream().use { load(it) } }
val apiProps = Properties().apply { rootProject.file("api.properties").takeIf { it.exists() }?.inputStream()?.use { load(it) } }
val vCode = (project.findProperty("versionCode") as String?)?.toInt() ?: 1
val vName = (project.findProperty("versionName") as String?) ?: vProps.getProperty("versionName")

android {
    namespace = "com.narrativ.app"
    compileSdk = 35

    defaultConfig {
        applicationId = "com.narrativ.app"
        minSdk = 26
        targetSdk = 35
        versionCode = vCode
        versionName = vName
        // API base URL from android/api.properties (committed by hand; the worker deploy does not write it); empty = read the public repo directly
        buildConfigField("String", "API_URL", "\"${apiProps.getProperty("apiUrl", "")}\"")
    }

    signingConfigs {
        create("release") {
            // Keystore never lives in the repo: CI decodes it from the NARRATIV_KEYSTORE_B64 secret.
            System.getenv("NARRATIV_KEYSTORE")?.let { storeFile = file(it) }
            storePassword = System.getenv("NARRATIV_KS_PASS")
            keyAlias = "narrativ"
            keyPassword = System.getenv("NARRATIV_KS_PASS")
        }
    }

    buildTypes {
        debug {
            // dummy for debug; the CI screenshot job passes the real key (-PciAppKey) into an APK that never leaves the runner
            buildConfigField("String", "APP_KEY", "\"${(project.findProperty("ciAppKey") as String?) ?: "narrativ-app"}\"")
        }
        release {
            // No key in release builds: the APK is public. The owner types the key once (AccessKey.kt).
            buildConfigField("String", "APP_KEY", "\"\"")
            isMinifyEnabled = false
            signingConfig = signingConfigs.getByName("release")
        }
    }
    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
    kotlinOptions { jvmTarget = "17" }
    buildFeatures { compose = true; buildConfig = true }
    // Android Lint: known issues live in lint-baseline.xml; a new Error-level issue fails lintDebug.
    // Refresh the baseline: gradle :app:updateLintBaseline
    lint {
        baseline = file("lint-baseline.xml")
        abortOnError = true
    }
}

// Static analysis, bugs only (config/detekt.yml). CI runs detektDebug (with type resolution, app code without tests).
// Known findings live in detekt-baseline-debug.xml; only new ones fail. Refresh it with detektBaselineDebug.
detekt {
    buildUponDefaultConfig = true
    config.setFrom(rootProject.file("config/detekt.yml"))
    baseline = file("detekt-baseline.xml")  // the variant tasks add the variant: detektDebug reads detekt-baseline-debug.xml
    parallel = true
}
tasks.withType<Detekt>().configureEach {
    jvmTarget = "17"
    reports {
        xml.required.set(true)
        html.required.set(true)
        txt.required.set(false)
        sarif.required.set(false)
        md.required.set(false)
    }
}


dependencies {
    val bom = platform("androidx.compose:compose-bom:2024.12.01")
    implementation(bom)
    implementation("androidx.compose.ui:ui")
    implementation("androidx.compose.material3:material3")
    implementation("androidx.compose.material:material-icons-extended")
    implementation("androidx.compose.ui:ui-tooling-preview")
    implementation("androidx.activity:activity-compose:1.9.3")
    implementation("androidx.core:core-ktx:1.15.0")
    implementation("androidx.work:work-runtime-ktx:2.9.1")
    implementation("org.jetbrains.kotlinx:kotlinx-serialization-json:1.7.3")
    implementation("org.jetbrains.kotlinx:kotlinx-coroutines-android:1.9.0")
    // Ask Narrativ.ai: Gemini Nano on the phone through Android AICore (no model in the APK). beta2 carries Kotlin 2.2 class
    // metadata (so the compiler is Kotlin 2.1, root build.gradle.kts) and asks for the Kotlin 1.8 standard library; beta3 and
    // later ask for a Kotlin 2.3+ standard library, which needs a newer compiler.
    implementation("com.google.mlkit:genai-prompt:1.0.0-beta2")
    testImplementation("junit:junit:4.13.2")
    detektPlugins("io.nlopez.compose.rules:detekt:0.4.22")  // Compose rules built for detekt 1.23 / Kotlin 2.0.21
}
