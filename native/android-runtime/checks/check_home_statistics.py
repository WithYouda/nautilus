"""Compare native calendar binning with StudyClock.stats on temporary synthetic facts.

From the repository root: .venv/bin/python native/android-runtime/checks/check_home_statistics.py
Uses the existing Android SDK and JDK (ANDROID_HOME/JAVA_HOME or the local project toolchain).
"""

from contextlib import closing
from datetime import date
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

CHECKS = Path(__file__).resolve().parent
ROOT = CHECKS.parents[2]
sys.path.insert(0, str(ROOT / 'backend'))

from app.learning_service import LearningService
from app.learning_storage import open_learning_database
from app.study_clock import StudyClock


CASES = [
    # Both folds of 01:00, including overlapping intervals in reversed order.
    ('day', 'America/New_York', '2026-11-01', None, [
        ('2026-11-01T06:00:00Z', '2026-11-01T07:05:00Z'),
        ('2026-11-01T04:31:05.700000Z', '2026-11-01T06:11:09.100000Z'),
    ]),
    # Fractional seconds on either side of midnight must count towards both days.
    ('week', 'Asia/Shanghai', '2026-11-03', None, [
        ('2026-11-02T15:59:59.300000Z', '2026-11-02T16:00:00.400000Z'),
    ]),
    ('month', 'Australia/Lord_Howe', '2026-10-04', None, [
        ('2026-10-03T14:02:00Z', '2026-10-03T18:17:00Z'),
    ]),
    ('year', 'Europe/Berlin', '2026-11-19', None, []),
    ('range', 'Asia/Shanghai', '2026-11-02', '2026-11-04', [
        ('2026-11-01T01:00:00Z', '2026-11-08T17:00:00Z'),
    ]),
]


def tools():
    local = Path.home() / '.local/share/nautilus-toolchains'
    sdk = Path(os.getenv('ANDROID_HOME') or os.getenv('ANDROID_SDK_ROOT') or local / 'android-sdk')
    platforms = sorted((sdk / 'platforms').glob('android-*/android.jar'), reverse=True)
    if not platforms:
        raise SystemExit('Set ANDROID_HOME to the installed Android SDK.')
    if 'JAVA_HOME' in os.environ:
        bin_dir = Path(os.environ['JAVA_HOME']) / 'bin'
    elif javac := shutil.which('javac'):
        bin_dir = Path(javac).resolve().parent
    else:
        installed = sorted(local.glob('jdk-*/bin/javac'), reverse=True)
        if not installed:
            raise SystemExit('Set JAVA_HOME to the installed JDK.')
        bin_dir = installed[0].parent
    return bin_dir, platforms[0]


def check():
    java, android_jar = tools()
    model = ROOT / 'native/python-probe/app/src/main/java/com/nautilus/pythonprobe/HomeReadModel.java'
    owner = {'id': 'synthetic-owner', 'device_id': 'synthetic-device', 'display_name': 'Test',
             'timezone': 'UTC', 'created_at': '2026-01-01T00:00:00Z'}
    with TemporaryDirectory() as tmp, closing(open_learning_database(Path(tmp) / 'learning.sqlite3')) as db:
        subprocess.run([java / 'javac', '-encoding', 'UTF-8', '-cp', android_jar, '-d', tmp,
                        model, CHECKS / 'HomeStatisticsCheck.java'], check=True)
        learning = LearningService(db)
        learning.principal(owner)
        clock = StudyClock(learning)
        for kind, zone, anchor, end, intervals in CASES:
            with db.transaction() as conn:
                conn.execute('DELETE FROM study_clock_interval')
                conn.execute('DELETE FROM study_clock_period')
                for n, (start, finish) in enumerate(intervals):
                    key = str(n)
                    conn.execute("""INSERT INTO study_clock_period (id,owner_id,status,started_at,finished_at)
                                    VALUES (?,?,'finished',?,?)""", (key, owner['id'], start, finish))
                    conn.execute('INSERT INTO study_clock_interval VALUES (?,?,?,?)', (key, key, start, finish))
            stats = clock.stats(owner, kind, date.fromisoformat(anchor), zone, date.fromisoformat(end) if end else None)
            bins = stats['bins']
            cmd = [java / 'java', '-cp', os.pathsep.join([tmp, str(android_jar)]),
                   'com.nautilus.pythonprobe.HomeStatisticsCheck', kind, zone, stats['first'], stats['last'],
                   str(len(bins)), *(stamp for pair in intervals for stamp in pair)]
            actual = [json.loads(line) for line in subprocess.check_output(cmd, text=True).splitlines()]
            expected = [[int(stats['seconds']), stats['days'], int(stats['span_seconds'])],
                        [int(b['seconds']) for b in bins], [len(b['segments']) for b in bins]]
            if actual != expected:
                raise AssertionError(f'{kind} {zone}: native {actual}; backend {expected}')
            print(f'{kind} {zone}: {len(bins)} bins matched')


if __name__ == '__main__':
    check()
