#!/bin/zsh
set -euo pipefail
cd "${0:A:h}"
app="$PWD/build/Android Finder.app"
mkdir -p "$app/Contents/MacOS" "$app/Contents/Resources"
xcrun swiftc -parse-as-library -O -target arm64-apple-macosx14.0 Sources/AndroidFinder.swift -o "$app/Contents/MacOS/AndroidFinder"
cp Sources/bridge.py "$app/Contents/Resources/bridge.py"
cp "$(command -v adb)" "$app/Contents/Resources/adb"
cp Sources/Help.html "$app/Contents/Resources/Help.html"
xcrun swift Sources/MakeIcon.swift build/AppIcon.iconset
iconutil -c icns build/AppIcon.iconset -o "$app/Contents/Resources/AppIcon.icns"
python3 - "$app" <<'PY'
import os,plistlib,re,sys,shutil
from pathlib import Path
app=Path(sys.argv[1])
version=os.environ.get('APP_VERSION','1.0.0').removeprefix('v')
if not re.fullmatch(r'\d+\.\d+\.\d+',version):
    raise ValueError('APP_VERSION must be a version such as 1.0.0 or v1.0.0')
info={'CFBundleExecutable':'AndroidFinder','CFBundleIdentifier':'io.github.Zellias.AndroidFinder',
      'CFBundleName':'Android Finder','CFBundleDisplayName':'Android Finder',
      'CFBundlePackageType':'APPL','CFBundleShortVersionString':version,
      'CFBundleVersion':os.environ.get('BUILD_NUMBER','1'),
      'CFBundleIconFile':'AppIcon',
      'LSMinimumSystemVersion':'14.0','NSHighResolutionCapable':True,
      'NSAppTransportSecurity':{'NSAllowsLocalNetworking':True}}
with (app/'Contents/Info.plist').open('wb') as f:plistlib.dump(info,f)
notice=Path(shutil.which('adb')).resolve().parent/'NOTICE.txt'
shutil.copy2(notice,app/'Contents/Resources/Android-platform-tools-NOTICE.txt')
PY
codesign --force --deep --sign - "$app"
echo "$app"
