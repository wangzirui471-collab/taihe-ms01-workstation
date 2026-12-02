/* 体感乒乓 · 动作判定探针（node tests/gesture_probe.js）
 * 用合成骨骼帧驱动 readAssistGesture，检查"人的动作"到"球的球种"是否按设计对上。
 * 输出一张对照表，用来发现阈值重叠、动作被判成别的球种这类问题。
 *
 * 坐标约定：右手持拍者正面站立时，持拍手在画面左侧（nx 为负）。
 * 所以正手位是 nx < 0，反手位（跨胸）是 nx > 0。
 */
'use strict';
var path = require('path');
var ROOT = path.join(__dirname, '..');
[
  'core/constants.js', 'core/physics.js', 'core/paddle.js',
  'core/rules.js', 'core/court.js', 'core/ai.js', 'core/match.js',
  'input/frame.js', 'input/calibrator.js', 'input/hand_tracker.js',
  'input/body_tracker.js', 'input/source.js', 'input/pipeline.js'
].forEach(function (f) { require(path.join(ROOT, f)); });

var PP = globalThis.PP, K = PP.constants, COCO = K.COCO;
var DT = 1 / 30;

function makeScene(part) {
  var center = [0.50, 0.40], width = 0.16;
  var pose = new Array(17);
  for (var i = 0; i < 17; i++) pose[i] = [center[0], center[1]];
  pose[COCO.R_SHOULDER] = [center[0] - 0.06, center[1]];
  pose[COCO.L_SHOULDER] = [center[0] + 0.06, center[1]];
  return {
    frame: { ok: true, personId: 1, pose17: pose, hands: { left: null, right: null },
             ranges: new Array(17).fill(NaN), mirror: false },
    body: { ok: true, shoulderCenter: center, shoulderWidth: width, arm: { wrist: null },
            stanceOffset: [0, 0, 0], locomotion: { x: 0, z: PP.court.HOME } },
    center: center, width: width, part: part
  };
}

function setWrist(s, nx, ny) {
  var p = [s.center[0] + nx * s.width, s.center[1] + ny * s.width];
  s.frame.pose17[s.part === 'left' ? COCO.L_WRIST : COCO.R_WRIST] = p;
  s.body.arm.wrist = p;
  return p;
}

function freshPipe(part) {
  var m = new PP.match.Match({ difficulty: 'novice', firstServer: 'player',
                               rng: function () { return 0.5; } });
  return new PP.pipeline.Pipeline({ match: m, part: part || 'right' });
}

var clock = 0;
/* 静止几十帧：把 0.12s 的滑动窗口灌满，避免上一段动作污染这一次。 */
function hold(pipe, s, nx, ny, frames) {
  setWrist(s, nx, ny);
  for (var i = 0; i < (frames || 6); i++) {
    clock += DT;
    pipe.readAssistGesture(s.frame, s.body, DT, clock);
  }
}

/* 沿缓动曲线从 from 移到 to，记录这一段里判出的动作与峰值判据。 */
function stroke(pipe, s, from, to, frames) {
  var kind = 'block', side = null, peak = { speed: 0, travel: 0, vertical: 0, horizontal: 0 };
  for (var i = 0; i <= frames; i++) {
    var u = i / frames;
    var e = u < .5 ? 2 * u * u : 1 - Math.pow(-2 * u + 2, 2) / 2;
    setWrist(s, from[0] + (to[0] - from[0]) * e, from[1] + (to[1] - from[1]) * e);
    clock += DT;
    var out = pipe.readAssistGesture(s.frame, s.body, DT, clock);
    var m = pipe.lastMetrics;
    if (m && m.speed > peak.speed) peak = { speed: m.speed, travel: m.travel,
                                            vertical: m.vertical, horizontal: m.horizontal };
    if (out) { side = out.side; if (out.kind !== 'block') kind = out.kind; }
  }
  return { kind: kind, side: side, peak: peak };
}

function move(from, to, frames) { return { from: from, to: to, frames: frames }; }

var bad = 0, fail = 0;
function line(tag, name, want, got, extra) {
  var good = want === got;
  if (!good) { bad++; }
  console.log('  ' + (good ? 'OK  ' : 'BAD ') + name.padEnd(12) +
    ' 期望 ' + String(want).padEnd(19) + ' 实得 ' + String(got).padEnd(19) + (extra || ''));
}

/* ---------------- 1. 发球旋向 ---------------- */
console.log('\n=== 1. 展手方向 -> 发球旋向 ===');
var sv = PP.pipeline.serveVariantFromSwipe;
[
  ['不动手', 0, 0, 'plain'],
  ['往左', -0.30, 0, 'leftspin'],
  ['往右', 0.30, 0, 'rightspin'],
  ['往上', 0, 0.28, 'topspin'],
  ['往下', 0, -0.26, 'backspin'],
  ['左上', -0.30, 0.28, 'topspin-leftspin'],
  ['右上', 0.30, 0.28, 'topspin-rightspin'],
  ['左下', -0.30, -0.26, 'backspin-leftspin'],
  ['右下', 0.30, -0.26, 'backspin-rightspin']
].forEach(function (c) { line('serve', c[0], c[3], sv(c[1], c[2])); });
// 自然抖动不该被判成旋
[[0.20, 0], [0, 0.19], [-0.22, 0], [0, -0.18]].forEach(function (c) {
  line('serve', '抖动(' + c[0] + ',' + c[1] + ')', 'plain', sv(c[0], c[1]));
});

/* ---------------- 2. 回球动作 ---------------- */
console.log('\n=== 2. 挥拍动作 -> 球种（右手持拍）===');
var motion = {
  '不动':        [move([-0.55, 0.15], [-0.55, 0.15], 12), 'block'],
  '往下慢切':    [move([-0.55, 0.05], [-0.55, 0.55], 9), 'cut'],
  '往下快切':    [move([-0.55, 0.05], [-0.55, 0.55], 4), 'cut'],
  '慢慢上挥':    [move([-0.55, 0.55], [-0.55, 0.00], 16), 'topspin'],
  '轻抬(拉球带)': [move([-0.55, 0.30], [-0.55, 0.05], 12), 'topspin'],
  '中速上挥':    [move([-0.55, 0.55], [-0.55, -0.20], 10), 'smash'],  // 已过扣杀线 2.10，见报告说明
  '大幅快上':    [move([-0.55, 0.60], [-0.55, -0.90], 5), 'smash'],
  '快速横挥':    [move([-0.60, 0.10], [0.70, 0.10], 6), 'drive'],
  '极快横挥':    [move([-0.70, 0.10], [0.75, 0.10], 4), 'drive'],
  '反手快挥':    [move([0.10, 0.10], [0.70, 0.10], 5), 'drive']
};
Object.keys(motion).forEach(function (name) {
  var s = makeScene('right'), p = freshPipe('right');
  var spec = motion[name][0], want = motion[name][1];
  hold(p, s, spec.from[0], spec.from[1], 8);
  var r = stroke(p, s, spec.from, spec.to, spec.frames);
  var m = r.peak;
  line('stroke', name, want, r.kind,
    ' 速度 ' + m.speed.toFixed(2) + ' 位移 ' + m.travel.toFixed(2) +
    ' 竖 ' + m.vertical.toFixed(2) + ' 横 ' + m.horizontal.toFixed(2));
  if (r.kind !== want) fail++;
});

/* ---------------- 3. 正反手判定 ---------------- */
console.log('\n=== 3. 正反手判定 ===');
[['正手位（持拍侧外展）', -0.60, 'forehand'], ['反手位（跨胸）', 0.30, 'backhand']]
  .forEach(function (c) {
    var s = makeScene('right'), p = freshPipe('right');
    hold(p, s, c[1], 0.15, 8);
    var r = stroke(p, s, [c[1], 0.15], [c[1], 0.05], 6);
    line('side', c[0], c[2], r.side);
    if (r.side !== c[2]) fail++;
  });

console.log('\n--- 汇总: 不符 ' + bad + ' 项 ---');
process.exit(bad ? 1 : 0);
