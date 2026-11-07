"""Cut a completed synthetic coach reply on the test AVD and recover through the same Android host."""
import argparse
import json
import subprocess
import time

from check_app_recovery import Device, PKG

TARGET = PKG + '.test/com.nautilus.runtime.HarnessRecoveryCheck'



def run(device, domain):
    marker_file = f'files/business-workspace/runtime/{domain}-check.json'
    if 'Nautilus_S5_Check' not in device.adb('emu','avd','name'):
        raise ValueError('Wrong AVD')
    def command(phase):
        return [*device.command,'shell','am','instrument','-w','-e','check',phase,TARGET]
    pending = subprocess.run([*device.command,'shell','run-as',PKG,'test','-e',marker_file]).returncode == 0
    if pending:
        device.adb('shell','am','force-stop',PKG)
    else:
        process = subprocess.Popen(command(domain+'-start'), stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True)
        try:
            deadline = time.monotonic()+80
            while time.monotonic()<deadline:
                marker = subprocess.run([*device.command,'shell','run-as',PKG,'cat',marker_file],capture_output=True,text=True)
                if marker.returncode == 0 and marker.stdout.strip():
                    edge = json.loads(marker.stdout)
                    assert edge['requests']==1
                    break
                if process.poll() is not None:
                    raise RuntimeError(process.stdout.read()[-2000:])
                time.sleep(.4)
            else:
                raise TimeoutError('Reply did not reach the durable boundary')
        finally:
            device.adb('shell','am','force-stop',PKG)
            process.communicate(timeout=15)
    output = subprocess.check_output(command(domain+'-resume'),timeout=80,text=True)
    for line in output.splitlines():
        if line.startswith('INSTRUMENTATION_RESULT: recovery='):
            result = json.loads(line.split('=',1)[1])
            if result.get('passed') and result.get('requests_after_restart') == 0:
                return result
    raise RuntimeError(output[-2000:])


if __name__ == '__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--adb',default='adb'); parser.add_argument('--serial',required=True)
    parser.add_argument('--domain',choices=('coach','discussion'),default='coach')
    args=parser.parse_args()
    print(json.dumps(run(Device(args.adb,args.serial),args.domain),ensure_ascii=False,indent=2))
