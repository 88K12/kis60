#!/bin/bash
# 안드로이드 설치 파일 만들기. 결과: $OUT/mom-notebook.apk
# 준비(우분투): apt-get install aapt apksigner zipalign dalvik-exchange libandroid-23-java, 그리고 JDK, node(playwright), npm
# KEY: 서명 열쇠 파일(.jks). 같은 열쇠로 만들어야 기록을 둔 채 새 판으로 바꿀 수 있다. 저장소에 올리지 말 것.
# KEY_PASS: 열쇠 암호.  ANDROID_JAR: 안드로이드 14 android.jar (없으면 메이븐에서 받는다)
set -euo pipefail
cd "$(dirname "$0")"; : "${KEY:?}" "${KEY_PASS:?}"; export KEY_PASS
OUT=$(realpath -m "${OUT:-build}"); W=$OUT/work; rm -rf "$W"; mkdir -p "$W"/{assets/font,res,cls,npm}
JAR=${ANDROID_JAR:-$OUT/android-14.jar}
[ -f "$JAR" ] || curl -fsSL -o "$JAR" https://repo1.maven.org/maven2/org/robolectric/android-all/14-robolectric-10818077/android-all-14-robolectric-10818077.jar
(cd "$W/npm" && npm pack @fontsource/jua@6.0.1 --silent >/dev/null && tar xzf ./*.tgz)
cp "$W"/npm/package/files/*.woff2 "$W/assets/font/"; cp "$W/npm/package/LICENSE" "$W/assets/font/"
python3 - "$W" <<'PY'
import re,sys
w=sys.argv[1]; s=open('../index.html').read()
css=re.sub(r",\s*url\([^)]*\.woff\)\s*format\([^)]*\)","",open(w+'/npm/package/index.css').read()).replace('./files/','font/')
s,n=re.subn(r'<link href="https://fonts[^>]*>',lambda m:'<style>'+css+'</style>',s); assert n==1
s,n=re.subn(r'light-dark\((#\w+),(#\w+)\)',r'\1',s); assert n and 'light-dark(' not in s   # 오래된 휴대폰을 위해 밝은 색만
s=s.replace('color-scheme:light dark','color-scheme:light')
open(w+'/assets/index.html','w').write(s)
PY
cp -r res/. "$W/res/"; node icon.js "$W/res"
aapt package -f -M AndroidManifest.xml -S "$W/res" -A "$W/assets" -I "$JAR" -F "$W/a.apk"
javac -nowarn -source 8 -target 8 -encoding UTF-8 -bootclasspath "$JAR:/usr/lib/android-sdk/platforms/android-23/android.jar" -d "$W/cls" src/app/notebook/*.java
(cd "$W/cls" && dalvik-exchange --dex --min-sdk-version=24 --output="$W/classes.dex" .)
(cd "$W" && aapt add a.apk classes.dex >/dev/null)
zipalign -f 4 "$W/a.apk" "$W/b.apk"
apksigner sign --ks "$KEY" --ks-pass env:KEY_PASS --out "$OUT/mom-notebook.apk" "$W/b.apk"
apksigner verify --min-sdk-version 24 "$OUT/mom-notebook.apk"; ls -l "$OUT/mom-notebook.apk"
