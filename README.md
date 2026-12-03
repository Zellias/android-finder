# Android Finder — Android File Transfer for macOS

**Browse and transfer Android files directly in Finder over USB.** Android Finder is a native SwiftUI Mac app that mounts your phone’s shared internal storage as a writable Finder volume, using Android Debug Bridge (ADB) and macOS’s built-in WebDAV filesystem.

[![macOS 14+](https://img.shields.io/badge/macOS-14%2B-007AFF)](#requirements)
[![Apple Silicon](https://img.shields.io/badge/Mac-Apple%20Silicon-333333)](#requirements)
[![SwiftUI](https://img.shields.io/badge/UI-SwiftUI-F05138)](Sources/AndroidFinder.swift)
[![Build macOS app](https://github.com/Zellias/android-finder/actions/workflows/build-macos.yml/badge.svg)](https://github.com/Zellias/android-finder/actions/workflows/build-macos.yml)

![Android Finder on macOS showing USB debugging setup instructions for connecting an Android phone](docs/images/usb-debugging-setup.png)

*Actual app window with the connection guide expanded. No phone files or device identifiers are shown.*

[Download the app](#download-the-latest-release) · [Build the app](#build-and-install) · [Connect a phone](#connect-your-android-phone) · [Troubleshooting](#troubleshooting) · [Report an issue](https://github.com/Zellias/android-finder/issues)

## What you can do

- Browse Android folders such as **Download**, **DCIM**, **Pictures**, and **Documents** in Finder.
- Copy files between your Android phone and Mac with normal Finder actions.
- Create folders, rename files, and delete files on the phone.
- Open the phone volume or eject it from the native app and menu-bar controls.
- Transfer Persian and other Unicode filenames through the mounted volume.

Files stay on the phone until you copy them elsewhere. Finder changes affect the phone directly, so finish transfers and eject the volume before unplugging the cable. Closing the app window keeps the menu-bar app running.

## Requirements

| Component | Requirement |
| --- | --- |
| Mac | Apple Silicon running macOS 14 or newer |
| Build tools | Xcode Command Line Tools, including Swift and `/usr/bin/python3` |
| Android tools | `adb` available on your Mac’s `PATH` when building |
| Phone | USB debugging enabled and this Mac authorized |
| ADB features | Device support for `stat_v2` and `ls_v2` |
| Connection | USB data cable |

The app is ad-hoc signed; a notarized download is not currently provided. The Python bridge uses the standard library, and builds bundle ADB and its third-party notices. Running the app still requires `/usr/bin/python3` from Xcode Command Line Tools on your Mac.

## Download the latest release

Download **AndroidFinder-macos-arm64.zip** from [GitHub Releases](https://github.com/Zellias/android-finder/releases/latest), unzip it, and copy **Android Finder.app** to Applications. The matching `.sha256` file is attached to the same release.

Version tags such as `v1.0.0` trigger a build and publish a GitHub Release only after the app and packaged ZIP pass verification. The tag version is written into the app’s bundle metadata. Release assets remain available beyond the Actions artifact retention period.

## Download a development build

1. Open [Build macOS app in Actions](https://github.com/Zellias/android-finder/actions/workflows/build-macos.yml) and select a successful run on `main`.
2. Download the **AndroidFinder-macos-arm64** artifact at the bottom of the run page. GitHub requires you to sign in to download artifacts.
3. Extract the artifact, then unzip `AndroidFinder-macos-arm64.zip` and copy **Android Finder.app** to Applications.

The artifact includes a SHA-256 checksum. In the extracted artifact directory, verify it with:

```sh
shasum -a 256 -c AndroidFinder-macos-arm64.zip.sha256
```

Builds run on pushes to `main`, version tags, pull requests, and manual **Run workflow** requests. Each run checks source syntax, builds the Apple Silicon app, verifies its signature and architecture, and uploads a ZIP that preserves the app’s executable permissions. Development artifacts are retained for 14 days. The physical-phone integration test runs separately on a Mac with a connected Android device.

## Build and install

Install [Xcode Command Line Tools](https://developer.apple.com/xcode/resources/) and [Android SDK Platform-Tools](https://developer.android.com/tools/releases/platform-tools). If you use Homebrew, Platform-Tools can be installed with:

```sh
brew install --cask android-platform-tools
```

Then build the Mac app:

```sh
git clone https://github.com/Zellias/android-finder.git
cd android-finder
./build.sh
open 'build/Android Finder.app'
```

The app is created at `build/Android Finder.app`. You can copy it into your Applications folder after building.

## Connect your Android phone

1. Connect the phone with a USB data cable and unlock it.
2. Enable **Developer options** in Android Settings. This usually means tapping **Build number** seven times under **About phone**; on Xiaomi phones, tap **OS version**.
3. Enable **USB debugging** in Developer options.
4. Approve this Mac in the authorization dialog on the phone.
5. In Android Finder, select **Connect to Finder**.

The mounted volume exposes shared internal storage (`/sdcard`). Open it using **Open in Finder**. Mount folders are created under `~/Android Devices`.

## Troubleshooting

### My Android phone does not appear

Unlock it, check that the cable supports data, enable USB debugging, and click **Refresh**. To inspect the ADB connection, run:

```sh
adb devices -l
```

An `unauthorized` device needs approval on the phone. For an `offline` device, reconnect the cable and try again.

### Is this an Android File Transfer alternative for Mac?

Android Finder provides Android-to-Mac file transfers through Finder. Its connection uses **ADB**, so USB debugging and authorization are required. It does **not** implement MTP or replace a phone’s USB driver.

### Why can’t I open some Android folders?

The app exposes shared internal storage. Protected app data and restricted Android folders remain subject to the phone’s permissions. It does not provide root access. Copy files to your Mac before editing them in applications that require local storage.

### Why won’t the phone eject?

Finish copying and close open phone files, then use **Eject** in the app or Finder. Keep Android Finder running while the volume is mounted. Finder may create its usual metadata files on the phone.

### Where are the logs?

Connection-service errors are written to `~/Library/Logs/Android Finder/bridge.log`. Before sharing diagnostics in a public issue, remove personal paths and device identifiers.

## How it works

```text
Finder ↔ macOS WebDAV filesystem ↔ local Python bridge ↔ ADB ↔ Android shared storage
```

The bridge listens only on `127.0.0.1`, requires an unpredictable per-session URL, rejects browser origins, and limits paths to shared storage, including resolved symlink targets. Transfers use the existing ADB authorization keys. File uploads write to a temporary sibling and rename it after completion, preserving the previous file if an upload fails. The bridge exits if its parent app disappears.

This architecture uses macOS’s existing WebDAV support. No custom kernel extension is included. See the [app help](Sources/Help.html), [SwiftUI app](Sources/AndroidFinder.swift), and [ADB/WebDAV bridge](Sources/bridge.py) for implementation details.

## Verification

The mounted volume has been tested on an authorized Android phone for browsing, a **5 MiB read/write with hash verification**, copying, renaming, folder creation, and deletion. HTTP/ADB checks cover Unicode filenames, byte ranges, file locking, and access boundaries.

To repeat the integration checks with exactly one authorized phone connected:

```sh
/usr/bin/python3 tests/integration.py
```

The test creates a uniquely named temporary folder under the phone’s Download directory, mounts a temporary test volume, and removes that test folder afterward. Read [the test source](tests/integration.py) before running it on your device.

## Contributing

[Open an issue](https://github.com/Zellias/android-finder/issues) with your macOS version, phone model, Android version, and a description of the problem. Include whether `adb devices -l` reports `device`, `unauthorized`, or `offline`; omit the actual device identifier. Pull requests for compatibility, transfer reliability, and Finder integration are welcome.
