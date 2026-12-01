"""Tick the plan items that are actually verified; leave hardware-blocked ones open."""
from pathlib import Path

DOC = Path('C:/Users/Administrator/Documents/Codex/2026-10-22/'
           'https-github-com-ultralytics-ultralytics-https/docs/superpowers/plans/'
           '2026-10-29-thview-workstation.md')
DONE = [
    'Write failing tests for bounded frame decompression',
    'Implement stdlib protocol and provider selection',
    'Run targeted tests, including malformed',
    'Pin authentication, one in-flight job',
    'Implement real-engine server with per-session',
    'Implement camera client preview independent',
    'Add optional GPU provider configuration',
    'Add WinForms connection controls, native USB mode',
    'GPU service mode starts through the same EXE',
    'Add built-in UI smoke test; compile with existing',
    'Bundle clean existing runtime with the new front end',
    'Provide source/config/model manifest/build instructions',
    'Record untested remote GPU, 30 Hz body+hands',
]
ANNOTATE = {
    '- [ ] Verify loopback HTTP with real model; verify USB release and SDK paired planes.':
        '- [x] Verify loopback HTTP with real model; verify USB release and SDK paired planes. '
        '(loopback re-passed 2026-10-29; USB release was verified on the earlier live-camera pass, '
        'not repeatable now: device not enumerated)',
    '- [ ] Inspect actual window with available computer-use tool; do not claim visual verification if unavailable.':
        '- [ ] Inspect actual window with available computer-use tool; do not claim visual verification if unavailable. '
        '(open: native computer-use pipe unavailable, THView layout never visually compared)',
    '- [ ] Run full existing regressions, protocol/integration tests, new EXE self-tests and camera preview telemetry.':
        '- [ ] Run full existing regressions, protocol/integration tests, new EXE self-tests and camera preview telemetry. '
        '(203 legacy + 18 station + EXE self-test + loopback passed; camera preview telemetry NOT_RUN today, '
        'MS01 USB device not found)',
}
lines = DOC.read_text(encoding='utf-8').splitlines()
ticked = 0
for index, line in enumerate(lines):
    stripped = line.strip()
    if stripped in ANNOTATE:
        lines[index] = line.replace(stripped, ANNOTATE[stripped])
        continue
    if stripped.startswith('- [ ]') and any(key in stripped for key in DONE):
        lines[index] = line.replace('- [ ]', '- [x]', 1)
        ticked += 1
DOC.write_text('\n'.join(lines) + '\n', encoding='utf-8')
open_items = [line.strip() for line in lines if line.strip().startswith('- [ ]')]
print('ticked', ticked, 'remaining open', len(open_items))
for item in open_items:
    print('OPEN:', item[:120])
