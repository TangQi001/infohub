#!/usr/bin/env bash
set -euo pipefail
set +x

mkdir -p "$HOME" "$GRADLE_USER_HOME" "$ANDROID_HOME"
# The SDK, signing files, and published APK share this lock across build invocations.
exec 9>/cache/build.lock
flock 9

sdk_proxy=()
if [[ ${INFOHUB_BUILD_PROXY:-} == 1 ]]; then
    sdk_proxy=(--proxy=http --proxy_host=host.docker.internal --proxy_port=7890)
    export JAVA_TOOL_OPTIONS='-Dhttp.proxyHost=host.docker.internal -Dhttp.proxyPort=7890 -Dhttps.proxyHost=host.docker.internal -Dhttps.proxyPort=7890'
fi

sdk_tools="$ANDROID_HOME/cmdline-tools/15859902"
platform="$ANDROID_HOME/platforms/android-36/android.jar"
build_tools="$ANDROID_HOME/build-tools/36.0.0"
if [[ ! -x "$sdk_tools/bin/sdkmanager" ]]; then
    staging=$(mktemp -d /cache/sdk-tools.XXXXXXXX)
    trap 'rm -rf -- "$staging"' EXIT
    curl --fail --silent --show-error --location --retry 2 --connect-timeout 20 \
        https://dl.google.com/android/repository/commandlinetools-linux-15859902_latest.zip \
        --output "$staging/tools.zip"
    printf '%s  %s\n' 4e4c464f145a7512b57d088ac6c278c03c9eea610886b35a5e0804e74eedf583 \
        "$staging/tools.zip" | sha256sum --check
    (cd "$staging" && jar xf tools.zip)
    chmod +x "$staging/cmdline-tools/bin/"*
    mkdir -p "$(dirname "$sdk_tools")"
    mv "$staging/cmdline-tools" "$sdk_tools"
    rm -rf -- "$staging"
    trap - EXIT
fi

if [[ ! -f "$platform" || ! -x "$build_tools/apksigner" || ! -x "$build_tools/aapt2" ]]; then
    sdkmanager=("$sdk_tools/bin/sdkmanager" "--sdk_root=$ANDROID_HOME" "${sdk_proxy[@]}")
    # sdkmanager closes the pipe once it has read the answers it needs.
    if ! (set +o pipefail; yes | "${sdkmanager[@]}" --licenses >/dev/null); then
        printf 'Android SDK license acceptance failed.\n' >&2
        exit 1
    fi
    "${sdkmanager[@]}" 'platforms;android-36' 'build-tools;36.0.0'
fi

keystore=/signing/infohub-release.jks
pending=/signing/.infohub-key-pending
if [[ ! -f "$keystore" && ! -f "$INFOHUB_SIGNING_PROPERTIES" && ! -d "$pending" ]]; then
    (
        umask 077
        staging=$(mktemp -d /signing/.new.XXXXXXXX)
        trap 'rm -rf -- "$staging"' EXIT
        export INFOHUB_SIGNING_PASSWORD
        INFOHUB_SIGNING_PASSWORD=$(openssl rand -hex 32)
        if ! keytool -genkeypair -keystore "$staging/infohub-release.jks" \
            -storetype JKS -alias infohub -keyalg RSA -keysize 4096 -validity 36500 \
            -dname 'CN=InfoHub Release' -storepass:env INFOHUB_SIGNING_PASSWORD \
            -keypass:env INFOHUB_SIGNING_PASSWORD >/dev/null 2>&1; then
            printf 'InfoHub signing key generation failed.\n' >&2
            exit 1
        fi
        printf 'storePassword=%s\nkeyPassword=%s\n' \
            "$INFOHUB_SIGNING_PASSWORD" "$INFOHUB_SIGNING_PASSWORD" > "$staging/keystore.properties"
        chmod 600 "$staging/infohub-release.jks" "$staging/keystore.properties"
        mv "$staging" "$pending"
    )
fi
if [[ -d "$pending" ]]; then
    # Keep the staged pair until both files are linked, so an interrupted first build can resume.
    [[ -f "$keystore" ]] || ln "$pending/infohub-release.jks" "$keystore"
    [[ -f "$INFOHUB_SIGNING_PROPERTIES" ]] || ln "$pending/keystore.properties" "$INFOHUB_SIGNING_PROPERTIES"
    rm -f "$pending/infohub-release.jks" "$pending/keystore.properties"
    rmdir "$pending"
fi
if [[ ! -f "$keystore" || ! -f "$INFOHUB_SIGNING_PROPERTIES" ]]; then
    printf 'The existing signing key and keystore.properties must be present together.\n' >&2
    exit 1
fi
chmod 600 "$keystore" "$INFOHUB_SIGNING_PROPERTIES"

./gradlew --no-daemon --console=plain --project-cache-dir /cache/project \
    -Pkotlin.project.persistent.dir=/cache/kotlin :app:lintRelease :app:assembleRelease

apk=app/build/outputs/apk/release/app-release.apk
if ! "$build_tools/apksigner" verify --print-certs "$apk" >/dev/null; then
    printf 'APK signature verification failed.\n' >&2
    exit 1
fi
printf 'APK signature verification passed.\n'
badging=$("$build_tools/aapt2" dump badging "$apk")
printf '%s\n' "$badging" | sed -n -e '/^package:/p' -e '/^minSdkVersion:/p' \
    -e '/^targetSdkVersion:/p' -e '/^uses-permission/p' -e '/^application-label:/p'
grep -Fq "package: name='io.infohub.reader' versionCode='1' versionName='1.0.0'" <<< "$badging"
grep -Fxq "minSdkVersion:'26'" <<< "$badging"
grep -Fxq "targetSdkVersion:'36'" <<< "$badging"
grep -Fxq "application-label:'InfoHub'" <<< "$badging"
expected_permissions=$(printf '%s\n' \
    "uses-permission: name='android.permission.INTERNET'" \
    "uses-permission: name='io.infohub.reader.DYNAMIC_RECEIVER_NOT_EXPORTED_PERMISSION'")
if [[ $(sed -n '/^uses-permission/p' <<< "$badging" | LC_ALL=C sort) != "$expected_permissions" ]]; then
    printf 'APK permissions differ from the expected manifest.\n' >&2
    exit 1
fi

staging=$(mktemp /output/.infohub-1.0.0.XXXXXXXX)
trap 'rm -f -- "$staging"' EXIT
install -m 644 "$apk" "$staging"
mv -f "$staging" /output/infohub-1.0.0.apk
printf 'Published infohub-1.0.0.apk (%s bytes).\n' "$(stat -c '%s' /output/infohub-1.0.0.apk)"
