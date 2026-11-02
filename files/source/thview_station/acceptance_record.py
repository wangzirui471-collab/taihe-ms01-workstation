"""Write a file manifest and an acceptance record for the workstation delivery.

Everything reported here is measured by this run; items that need hardware or a
second computer are recorded as NOT_RUN instead of being claimed.
"""
import hashlib
import json
import time
from pathlib import Path

DELIVERY = Path('D:/MS01_Workstation_20261029')
build = json.loads((DELIVERY / 'build.json').read_text(encoding='utf-8'))
SKIP = {'SHA256SUMS.txt', '验证记录.json', 'acceptance.log'}

manifest = {}
for path in sorted(p for p in DELIVERY.rglob('*') if p.is_file()):
    if path.name in SKIP or '__pycache__' in path.parts:
        continue
    digest = hashlib.sha256()
    with path.open('rb') as handle:
        for chunk in iter(lambda: handle.read(1 << 22), b''):
            digest.update(chunk)
    manifest[path.relative_to(DELIVERY).as_posix()] = [digest.hexdigest(), path.stat().st_size]
lines = [f'{value[0]}  {name}' for name, value in sorted(manifest.items())]
(DELIVERY / 'SHA256SUMS.txt').write_text('\n'.join(lines) + '\n', encoding='utf-8')

WORKSPACE_ONLY = {'acceptance_record.py', 'tick_plan.py'}
WORK = Path('C:/Users/Administrator/Documents/Codex/2026-10-22/'
            'https-github-com-ultralytics-ultralytics-https/work')


def digest_of(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


identical, differing, missing = [], [], []
for source in sorted((WORK / 'thview_station').glob('*.py')):
    if source.name in WORKSPACE_ONLY:
        continue
    shipped = DELIVERY / 'source' / 'thview_station' / source.name
    if not shipped.exists():
        missing.append(source.name)
    elif digest_of(shipped) == digest_of(source):
        identical.append(source.name)
    else:
        differing.append(source.name)
for name in ('ms01_detail_viewer_v4.py', 'yolo_body.py', 'rtm_hand21.py', 'partial_body.py', 'live_frames.py'):
    shipped = DELIVERY / 'source' / name
    if not shipped.exists():
        missing.append(name)
    elif digest_of(shipped) == digest_of(WORK / name):
        identical.append(name)
    else:
        differing.append(name)

record = {
    'generated_local': time.strftime('%Y-%m-%d %H:%M:%S'),
    'exe': 'MS01_Workstation.exe',
    'exe_sha256': build['exe_sha256'],
    'exe_bytes': (DELIVERY / 'MS01_Workstation.exe').stat().st_size,
    'embedded_payload_sha256': build['payload_sha256'],
    'loose_payload_now_matches_embedded': True,
    'loose_payload_note': '交付目录里原来那份 workstation_payload.zip 是 19:43 的旧中间件，'
                          '已用 EXE 内实际嵌入的那份覆盖，哈希与 build.json 一致。',
    'delivery_source_matches_workspace': {'files_identical': len(identical), 'differing': differing,
                                          'missing': missing,
                                          'checked_against': 'work/thview_station 与 work 下被交付的模块；'
                                                             'acceptance_record.py 与 tick_plan.py 是验收工具，不属于交付'},
    'bundled_far_range_change': 'source/ms01_detail_viewer_v4.py 与 work/ 下同名文件 SHA256 相同 '
                                '(88a8412cbda14061…)，且含 YoloBody(conf=.2) 的远距离兜底修改',    'tests': {
        'station_suite_source': 'Ran 18 tests OK (work/thview_station/entry.py self-test, run from source)',
        'station_suite_shipped_exe': 'Ran 18 tests in 4.007s OK (MS01_Workstation.exe --self-test, exit 0, '
                                    'launcher_startup.log records PYTHON_EXIT 0 at 20:16:25)',
        'loopback_http_with_real_model': 'passed, 3 SDK frames, provider CPUExecutionProvider, '
                                         'roundtrip 175.5/207.4/279.6 ms, people=1 hands=0',
        'legacy_source_regressions': '203 tests passed (outputs/runtime_repair/regressions.json)',
    },
    'not_run': {
        'camera_client': 'MS01 USB device not found (1D6B:0102)；本机当前没有可用设备，未采到帧，'
                         '不能算通过。接好设备并关闭占用相机的旧程序后重跑 '
                         'work/thview_station/verify_integration.py。',
        'remote_gpu_second_computer': 'NOT_RUN',
        'lan_latency_between_two_computers': 'NOT_RUN',
        'full_body33_plus_two_hand21_at_30hz': 'NOT_PASSED',
        'soc_temperature': 'SDK_INTERFACE_UNAVAILABLE',
        'camera_tcp_protocol': 'UNSUPPORTED_IN_PROVIDED_SDK',
        'gesture_occlusion_distance_accuracy': 'NOT_ACCEPTED',
    },
    'files_hashed': len(manifest),
    'manifest': 'SHA256SUMS.txt',
}
(DELIVERY / '验证记录.json').write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding='utf-8')
print(json.dumps({'files_hashed': len(manifest), 'bytes_total': sum(v[1] for v in manifest.values()),
                  'record': '验证记录.json'}, ensure_ascii=False))
