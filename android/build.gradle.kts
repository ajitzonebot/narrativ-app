plugins {
    id("com.android.application") version "8.7.3" apply false
    id("org.jetbrains.kotlin.android") version "2.1.21" apply false
    id("org.jetbrains.kotlin.plugin.compose") version "2.1.21" apply false
    id("org.jetbrains.kotlin.plugin.serialization") version "2.1.21" apply false
    // static analysis (bugs only, see config/detekt.yml); 1.23.8 is the detekt built against Kotlin 2.0.21. Kotlin 2.1: the
    // on-device model library (ML Kit genai-prompt, Ask Narrativ.ai) carries Kotlin 2.2 metadata, which 2.0 cannot read
    id("io.gitlab.arturbosch.detekt") version "1.23.8" apply false
}
