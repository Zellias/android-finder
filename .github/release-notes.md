Browse Android shared storage directly in Finder over an authorized USB connection.

### Download

- **AndroidFinder-macos-arm64.zip** — Apple Silicon Mac app with bundled ADB.
- **AndroidFinder-macos-arm64.zip.sha256** — SHA-256 checksum for the ZIP.

Unzip the app and copy **Android Finder.app** to Applications. Enable USB debugging on your phone, authorize your Mac, then choose **Connect to Finder**.

### Requirements and signing

Apple Silicon, macOS 14 or newer, and `/usr/bin/python3` from Xcode Command Line Tools. The Android phone needs USB debugging and the ADB `stat_v2` and `ls_v2` features.

This build is ad-hoc signed, not Apple-notarized. It exposes shared internal storage using ADB and macOS WebDAV; it does not provide MTP or root access. Keep the app running while using the volume and eject before unplugging.

### Verification

GitHub Actions verifies the app signature and the app/ADB arm64 architectures before packaging. The release job downloads the artifact again and checks the ZIP checksum, extracted app signature, version, and executable permissions before publishing.

After downloading both assets into one directory, verify the ZIP with:

```sh
shasum -a 256 -c AndroidFinder-macos-arm64.zip.sha256
```
