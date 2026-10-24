"""Build the offline homepage preview from an already checked production web build.
Run with the repository venv; no network downloads, real records or runtime secrets.
"""
from pathlib import Path
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
import json, os, shutil, subprocess, sys, tempfile, zipfile, hashlib
ROOT = Path(__file__).resolve().parents[2]
SDK = Path(os.environ.get('ANDROID_HOME', Path.home()/'.local/share/nautilus-toolchains/android-sdk'))
JAVA = Path(os.environ.get('JAVA_HOME', Path.home()/'.local/share/nautilus-toolchains/jdk-21.0.12.1+1'))
TOOLS = SDK/'build-tools/37.0.0'
ANDROID = SDK/'platforms/android-37.0/android.jar'
OUT = ROOT/'tmp/home-preview-android'
OUT.mkdir(parents=True, exist_ok=True)
ASSETS = OUT/'assets'; ASSETS.mkdir(exist_ok=True)
if (ASSETS/'web').exists(): shutil.rmtree(ASSETS/'web')
shutil.copytree(ROOT/'frontend/dist', ASSETS/'web')
# Isolated defaults come from real response serializers, never from the trial.
sys.path[:0] = [str(ROOT/'backend'), str(ROOT/'backend/tests')]
from conftest import build_settings
from app.main import create_app
from fastapi.testclient import TestClient
from test_evidence_claims import authorize
from test_home import chat
from test_study_clock import insert
from app.study_clock import instant
preview_date = datetime.now(ZoneInfo('Asia/Shanghai')).date()
fixtures = {'preview_date': preview_date.isoformat(), 'preview_intervals': []}
with tempfile.TemporaryDirectory(prefix='nautilus-home-preview-') as directory:
    with TestClient(create_app(build_settings(Path(directory)))) as client:
        owner = authorize(client)
        service = client.app.state.study_clock; service.get(owner)
        for offset,hour,minutes in [(-4,1,24),(-3,9,35),(-2,12,48),(-1,2,17),(0,1,42)]:
            day = (preview_date + timedelta(days=offset)).isoformat()
            start, end = f'{day}T{hour:02}:00:00Z', f'{day}T{hour:02}:{minutes:02}:00Z'
            fixtures['preview_intervals'].append({'start': start, 'end': end})
            insert(service,owner['id'],start,end)
        cid=chat(client,owner,'列表与切片',f'{preview_date}T01:42:00Z')
        client.app.state.conversations.database.connection.execute("UPDATE message SET content=? WHERE conversation_id=? AND role='assistant'", ('负索引从列表末尾开始计数，最后一项的索引是 `-1`。\n\n```python\nitems = ["a", "b", "c"]\nprint(items[-1])  # c\n```\n\n试着把索引换成 `-2`，看看会取到哪一项。',cid))
        paths=['/api/health','/api/auth/status','/api/preferences','/api/ai/provider','/api/learning/state','/api/learning/home/clock','/api/learning/home/conversations','/api/learning/coach','/api/learning/coach/conversations','/api/learning/coach/reminders','/api/learning/records','/api/materials/library','/api/ai/conversations']
        for path in paths:
            result=client.get(path);assert result.status_code==200,(path,result.status_code)
            fixtures[path]=result.json()
        overview=client.get('/api/learning/home/overview?timezone=Asia%2FShanghai').json()
        overview['today']=preview_date.isoformat()
        def item(i,title,at,status='planned'):
            return dict(id=i,kind='task',title=title,plan_id=None,plan_title='Python 基础',action_id=None,due_at=at,status=status,estimate_min=15,estimate_max=25)
        overview['items']=[item('preview-1','阅读函数笔记',f'{preview_date}T01:00:00Z','completed'),item('preview-2','列表与切片练习',f'{preview_date}T08:00:00Z'),item('preview-3','整理今天的疑问',f'{preview_date}T12:00:00Z')]
        overview['overdue']=[item('preview-older','回看索引边界',f'{preview_date-timedelta(days=1)}T09:00:00Z')]
        fixtures['/api/learning/home/overview']=overview
        for kind in ('day','week','month','year'):
            fixtures['/api/learning/home/statistics:'+kind]=service.stats(owner,kind,preview_date,'Asia/Shanghai')
# No cookies, credential settings, access tokens, or real data were copied.
(ASSETS/'fixtures.json').write_text(json.dumps(fixtures,ensure_ascii=False))
res=OUT/'res/drawable';res.mkdir(parents=True,exist_ok=True)
shutil.copyfile(ROOT/'native/src-tauri/icons/128x128.png',res/'icon.png')
env={**os.environ,'JAVA_HOME':str(JAVA),'PATH':str(JAVA/'bin')+os.pathsep+os.environ['PATH']}
def run(*args): subprocess.run([str(a) for a in args],check=True,env=env)
run(TOOLS/'aapt2','compile','--dir',OUT/'res','-o',OUT/'resources.zip')
run(TOOLS/'aapt2','link','-o',OUT/'unsigned.apk','--manifest',ROOT/'native/home-preview/AndroidManifest.xml','-I',ANDROID,'-A',ASSETS,OUT/'resources.zip')
classes=OUT/'classes'
if classes.exists(): shutil.rmtree(classes)
classes.mkdir()
run(JAVA/'bin/javac','-source','8','-target','8','-bootclasspath',ANDROID,'-d',classes,ROOT/'native/home-preview/MainActivity.java')
dex=OUT/'dex';dex.mkdir(exist_ok=True)
run(TOOLS/'d8','--lib',ANDROID,'--min-api','26','--output',dex,*classes.rglob('*.class'))
with zipfile.ZipFile(OUT/'unsigned.apk','a',compression=zipfile.ZIP_DEFLATED) as apk:
    apk.write(dex/'classes.dex','classes.dex')
run(TOOLS/'zipalign','-f','4',OUT/'unsigned.apk',OUT/'aligned.apk')
keystore=Path.home()/'.android/debug.keystore'
if not keystore.is_file(): raise SystemExit('Existing local development signing key is required')
output=OUT/f'nautilus-home-{preview_date:%Y%m%d}-v8.apk'
run(TOOLS/'apksigner','sign','--ks',keystore,'--ks-key-alias','androiddebugkey','--ks-pass','pass:android','--key-pass','pass:android','--out',output,OUT/'aligned.apk')
run(TOOLS/'apksigner','verify','--verbose',output)
print(json.dumps({'apk':str(output),'bytes':output.stat().st_size,'sha256':hashlib.sha256(output.read_bytes()).hexdigest()}))
