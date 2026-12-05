#!/usr/bin/env bash
set -euo pipefail
set +x

mkdir -p "$HOME" "$GRADLE_USER_HOME" "$ANDROID_HOME"
# The SDK, signing files, and published APK share this lock across build invocations.
exec 9>/cache/build.lock
flock 9

sdk_proxy=()
if [[ ${INFOHUB_BUILD_PROXY:-} == 1 ]]; then
    # 从 HTTPS_PROXY（build.sh 传进来，形如 http://主机:端口）拆出主机和端口给 sdkmanager / Gradle。
    proxy_hostport=${HTTPS_PROXY#*://}
    proxy_hostport=${proxy_hostport%%/*}
    proxy_host=${proxy_hostport%:*}
    proxy_port=${proxy_hostport##*:}
    sdk_proxy=(--proxy=http "--proxy_host=$proxy_host" "--proxy_port=$proxy_port")
    export JAVA_TOOL_OPTIONS="-Dhttp.proxyHost=$proxy_host -Dhttp.proxyPort=$proxy_port -Dhttps.proxyHost=$proxy_host -Dhttps.proxyPort=$proxy_port"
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

# 版本号只在 app/build.gradle.kts 里写一次；发布文件名、校验和更新清单都从它来。
version_code=$(sed -n 's/^ *versionCode = \([0-9][0-9]*\).*/\1/p' app/build.gradle.kts)
version_name=$(sed -n 's/^ *versionName = "\([^"]*\)".*/\1/p' app/build.gradle.kts)
if [[ -z $version_code || -z $version_name ]]; then
    printf 'Cannot read versionCode/versionName from app/build.gradle.kts.\n' >&2
    exit 1
fi

apk=app/build/outputs/apk/release/app-release.apk
if ! "$build_tools/apksigner" verify --print-certs "$apk" >/dev/null; then
    printf 'APK signature verification failed.\n' >&2
    exit 1
fi
printf 'APK signature verification passed.\n'
badging=$("$build_tools/aapt2" dump badging "$apk")
printf '%s\n' "$badging" | sed -n -e '/^package:/p' -e '/^minSdkVersion:/p' \
    -e '/^targetSdkVersion:/p' -e '/^uses-permission/p' -e '/^application-label:/p'
grep -Fq "package: name='io.infohub.reader' versionCode='$version_code' versionName='$version_name'" <<< "$badging"
grep -Fxq "minSdkVersion:'26'" <<< "$badging"
grep -Fxq "targetSdkVersion:'36'" <<< "$badging"
grep -Fxq "application-label:'InfoHub'" <<< "$badging"
expected_permissions=$(printf '%s\n' \
    "uses-permission: name='android.permission.INTERNET'" \
    "uses-permission: name='android.permission.REQUEST_INSTALL_PACKAGES'" \
    "uses-permission: name='io.infohub.reader.DYNAMIC_RECEIVER_NOT_EXPORTED_PERMISSION'")
if [[ $(sed -n '/^uses-permission/p' <<< "$badging" | LC_ALL=C sort) != "$expected_permissions" ]]; then
    printf 'APK permissions differ from the expected manifest.\n' >&2
    exit 1
fi

apk_name="infohub-$version_name.apk"
staging=$(mktemp "/output/.infohub-$version_name.XXXXXXXX")
trap 'rm -f -- "$staging"' EXIT
install -m 644 "$apk" "$staging"
mv -f "$staging" "/output/$apk_name"
printf 'Published %s (%s bytes).\n' "$apk_name" "$(stat -c '%s' "/output/$apk_name")"

# 手机 App 的自动更新读这份清单（API 的 /api/app/android/latest），先写临时文件再改名，
# 免得手机读到写了一半的 JSON。更新说明取自 android/release-notes.txt（可选）。
notes=""
if [[ -f release-notes.txt ]]; then
    notes=$(head -c 1500 release-notes.txt | tr '\t\r' '  ' | tr -d '\000-\010\013\014\016-\037' \
        | sed -e 's/\\/\\\\/g' -e 's/"/\\"/g' | awk 'BEGIN { ORS = "\\n" } 1')
fi
manifest=$(mktemp /output/.latest.XXXXXXXX)
trap 'rm -f -- "$manifest"' EXIT
printf '{"version_code":%s,"version_name":"%s","file":"%s","size":%s,"sha256":"%s","notes":"%s"}\n' \
    "$version_code" "$version_name" "$apk_name" "$(stat -c '%s' "/output/$apk_name")" \
    "$(sha256sum "/output/$apk_name" | cut -d' ' -f1)" "$notes" > "$manifest"
chmod 644 "$manifest"
mv -f "$manifest" /output/latest.json
printf 'Published latest.json (versionCode %s).\n' "$version_code"
