import os, subprocess, tempfile, time, signal, json
from pathlib import Path
import xml.etree.ElementTree as ET
sdk = Path(os.environ['ANDROID_HOME'])
assert os.access('/dev/kvm', os.R_OK | os.W_OK), 'KVM_REQUIRED'
env = os.environ.copy()
base = Path(tempfile.mkdtemp(prefix='synthetic-android-'))
env['ANDROID_AVD_HOME'] = str(base / 'avds')
Path(env['ANDROID_AVD_HOME']).mkdir()
adb = str(sdk / 'platform-tools/adb')
def run(args, timeout=60, **kwargs):
    p = subprocess.run(args, env=env, capture_output=True, text=True, timeout=timeout, **kwargs)
    if p.returncode:
        raise RuntimeError(p.stdout + p.stderr)
    return p.stdout
def shell(*args, timeout=60):
    return run([adb, '-s', 'emulator-5580', 'shell', *args], timeout=timeout)
run([str(sdk / 'cmdline-tools/latest/bin/avdmanager'), 'create', 'avd', '-n', 'probe', '-k', 'system-images;android-33;default;x86_64'], input='no' + chr(10), timeout=120)
config = Path(env['ANDROID_AVD_HOME']) / 'probe.avd/config.ini'
with config.open('a') as f:
    f.write(chr(10).join(['', 'hw.lcd.width=480', 'hw.lcd.height=800', 'hw.lcd.density=160', '']))
run([adb, 'start-server'])
log = (base / 'emulator.log').open('w')
p = subprocess.Popen([str(sdk / 'emulator/emulator'), '-avd', 'probe', '-accel', 'on', '-no-window', '-no-audio', '-no-snapshot', '-no-boot-anim', '-no-metrics', '-gpu', 'swiftshader_indirect', '-ports', '5580,5581', '-memory', '2048', '-cores', '2'], env=env, stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
receipt = dict(status='NOT_PASSED', scope='infrastructure_only', paula_installed=False, physical_phone_used=False, arm64_verified=False, backup_verified=False)
try:
    deadline = time.monotonic() + 300
    boot = False
    while time.monotonic() < deadline:
        assert p.poll() is None, 'EMULATOR_EXITED'
        try:
            boot = shell('getprop', 'sys.boot_completed', timeout=15).strip() == '1'
        except (RuntimeError, subprocess.TimeoutExpired):
            boot = False
        if boot:
            break
        time.sleep(5)
    assert boot, 'BOOT_TIMEOUT'
    fingerprint = shell('getprop', 'ro.build.fingerprint').strip()
    assert 'sdk' in fingerprint and 'x86_64' in fingerprint, 'WRONG_DEVICE'
    receipt['fingerprint'] = fingerprint
    time.sleep(15)
    result = shell('am', 'start', '-W', '-a', 'android.intent.action.CREATE_DOCUMENT', '-c', 'android.intent.category.OPENABLE', '-t', 'application/octet-stream', '--es', 'android.intent.extra.TITLE', 'SYNTHETIC_PROBE.bin')
    print(result, flush=True)
    assert any(line.strip() == 'Status: ok' for line in result.splitlines()), 'PICKER_START_FAILED'
    shell('uiautomator', 'dump', '/data/local/tmp/probe.xml')
    root = ET.fromstring(shell('cat', '/data/local/tmp/probe.xml'))
    nodes = list(root.iter('node'))
    assert any(n.get('package') == 'com.android.documentsui' for n in nodes), 'PICKER_NOT_VISIBLE'
    assert not any('aerr_' in n.get('resource-id', '') for n in nodes), 'ANR_DIALOG'
    assert any(n.get('class') == 'android.widget.EditText' for n in nodes), 'FILENAME_FIELD_MISSING'
    shell('input', 'keyevent', 'KEYCODE_BACK')
    shell('input', 'keyevent', 'KEYCODE_HOME')
    shell('uiautomator', 'dump', '/data/local/tmp/after.xml')
    assert 'aerr_' not in shell('cat', '/data/local/tmp/after.xml'), 'ANR_AFTER_INTERACTION'
    receipt['status'] = 'PASS_BOOT_AND_PICKER_INFRASTRUCTURE'
finally:
    try:
        os.killpg(p.pid, signal.SIGTERM)
    except ProcessLookupError:
        pass
    try:
        p.wait(timeout=15)
    except subprocess.TimeoutExpired:
        os.killpg(p.pid, signal.SIGKILL)
        p.wait(timeout=10)
    log.close()
    print(json.dumps(receipt, sort_keys=True), flush=True)
    if receipt['status'] == 'NOT_PASSED':
        print((base / 'emulator.log').read_text(errors='replace')[-12000:])

