# Android Finder

A native SwiftUI Mac app that mounts authorized Android shared storage as a writable Finder volume. A bundled ADB binary handles the USB connection; a loopback-only WebDAV bridge uses the WebDAV filesystem already included with macOS.

Open **Android Finder**, connect an unlocked phone, approve USB debugging, and click **Connect to Finder**. Keep the app running while using the volume. Closing the window leaves the menu-bar app running. Eject through the app or Finder before disconnecting.

The app exposes shared internal storage (`/sdcard`), including Download, DCIM, Pictures, and Documents. It does not expose protected app data or provide MTP access. Android file permissions still apply. Finder can create its normal metadata files. Copy files locally before editing in applications that require local storage.

## Build

Requires Apple Silicon, macOS 14+, Xcode Command Line Tools (including `/usr/bin/python3`), and `adb` on PATH. The bundled bridge uses Python's standard library. The connected Android device must support the ADB `stat_v2` and `ls_v2` features.

```sh
git clone https://github.com/Zellias/android-finder.git
cd android-finder
./build.sh
open 'build/Android Finder.app'
```

The build is locally ad-hoc signed. It is not a notarized distributable or a custom kernel/USB driver. Mount folders are created under `~/Android Devices`. ADB keeps using the Mac's existing authorization keys. The bridge binds only to `127.0.0.1`, requires an unpredictable per-session URL, rejects browser origins, and limits paths to shared storage, including resolved symlink targets. File writes use a temporary sibling and rename after a complete transfer, preserving the previous file if an upload fails. The bridge exits if its parent app disappears.

The ADB binary's third-party notices are included in the app Resources. Logs are written to `~/Library/Logs/Android Finder/bridge.log` without logging capability URLs or filenames.

## Verification

`/usr/bin/python3 tests/integration.py` requires exactly one authorized connected Android phone. It creates a unique temporary folder under the phone's Download directory and removes only that folder afterward. It tests HTTP/ADB listing, Unicode filenames, transfers, ranges, locking, renaming, and access boundaries, then mounts the actual macOS WebDAV volume and tests 5 MiB read/write with hash verification, copying, renaming, folder creation, and deletion. It unmounts the test volume on exit.
