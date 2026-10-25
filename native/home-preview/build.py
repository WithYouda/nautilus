"""Build the Android service client using the existing local signing key.
--integration creates a separate debuggable package for isolated device checks.
"""
from pathlib import Path
import os, shutil, subprocess, sys, zipfile, hashlib, json
ROOT = Path(__file__).resolve().parents[2]
SDK = Path(os.environ.get('ANDROID_HOME', Path.home()/'.local/share/nautilus-toolchains/android-sdk'))
JAVA = Path(os.environ.get('JAVA_HOME', Path.home()/'.local/share/nautilus-toolchains/jdk-21.0.12.1+1'))
TOOLS = SDK/'build-tools/37.0.0'
ANDROID = SDK/'platforms/android-37.0/android.jar'
integration = '--integration' in sys.argv
OUT = ROOT/'tmp'/('android-client-integration' if integration else 'android-client')
OUT.mkdir(parents=True, exist_ok=True)
manifest = (ROOT/'native/home-preview/AndroidManifest.xml').read_text()
if integration:
    manifest = manifest.replace('package="com.nautilus.homepreview"', 'package="com.nautilus.homepreview.integration"').replace('<application ', '<application android:debuggable="true" ')
(OUT/'AndroidManifest.xml').write_text(manifest)
res=OUT/'res/drawable';res.mkdir(parents=True,exist_ok=True)
shutil.copyfile(ROOT/'native/src-tauri/icons/128x128.png',res/'icon.png')
env={**os.environ,'JAVA_HOME':str(JAVA),'PATH':str(JAVA/'bin')+os.pathsep+os.environ['PATH']}
def run(*args): subprocess.run([str(a) for a in args],check=True,env=env)
run(TOOLS/'aapt2','compile','--dir',OUT/'res','-o',OUT/'resources.zip')
run(TOOLS/'aapt2','link','-o',OUT/'unsigned.apk','--manifest',OUT/'AndroidManifest.xml','-I',ANDROID,OUT/'resources.zip')
classes=OUT/'classes'
if classes.exists(): shutil.rmtree(classes)
classes.mkdir()
run(JAVA/'bin/javac','--release','8','-classpath',ANDROID,'-d',classes,ROOT/'native/home-preview/MainActivity.java')
dex=OUT/'dex';dex.mkdir(exist_ok=True)
run(TOOLS/'d8','--lib',ANDROID,'--min-api','26','--output',dex,*classes.rglob('*.class'))
with zipfile.ZipFile(OUT/'unsigned.apk','a',compression=zipfile.ZIP_DEFLATED) as apk:
    apk.write(dex/'classes.dex','classes.dex')
run(TOOLS/'zipalign','-f','4',OUT/'unsigned.apk',OUT/'aligned.apk')
keystore=Path.home()/'.android/debug.keystore'
if not keystore.is_file(): raise SystemExit('Existing local development signing key is required')
output=OUT/'nautilus-android-v9.apk'
run(TOOLS/'apksigner','sign','--ks',keystore,'--ks-key-alias','androiddebugkey','--ks-pass','pass:android','--key-pass','pass:android','--out',output,OUT/'aligned.apk')
run(TOOLS/'apksigner','verify','--verbose',output)
print(json.dumps({'apk':str(output),'bytes':output.stat().st_size,'sha256':hashlib.sha256(output.read_bytes()).hexdigest()}))
