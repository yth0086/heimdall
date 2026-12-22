# Heimdall Android Native App

Monochrome native Android client for Heimdall v2.1 featuring:
- **`HeimdallNotificationListener` (`NotificationListenerService`)**: Captures QQ (`com.tencent.mobileqq` / `com.tencent.tim`) notifications silently on-device with zero root/hook and zero ban risk, forwarding them to your Heimdall backend for Qwen event synthesis.
- **Native `DownloadManager` bridge**: One-tap attachment saving straight into `Downloads/Heimdall/`.
- **Remote Node Support**: Configure your Tailscale IP or Cloud Node URL + optional Bearer token inside the Bifrost tab.

## Build APK
```bash
# Sync latest monochrome mobile UI into Android assets
cp ../web/index.html app/src/main/assets/index.html

# Build debug/release APK with Android Studio or Gradle
./gradlew assembleRelease
```
