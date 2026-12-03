/* 体感乒乓 · 身体骨骼 -> 站位 / 重心 / 第一视角手臂
 *
 * 用户要求"其他骨骼点控制身体，完全贴合现实的运动"：
 *  - 肩髋横向偏移 -> 重心左右移动，带动球拍可达范围
 *  - 肩部相对髋部的深度差 -> 身体前倾（前压）/ 后仰
 *  - 肩 -> 肘 -> 腕 三点重建持拍手臂，渲染层只画这一条手臂（第一视角）
 */
;(function (G) {
  'use strict';
  var NS = (G.PP = G.PP || {});
  var K = NS.constants;
  var V = NS.physics;

  function BodyTracker(opts) {
    opts = opts || {};
    this.part = opts.part || 'right';
    this.baseTorso = null;
    this.baseDepth = null;
    this.feetBase = null;
    this.smoothStance = [0, 0, 0];
    // 三分区：画面和球桌都切成左/中/右三段，站在哪段球拍就落在哪段。
    // 连续映射时人一晃球拍就飘，分区后只有明确跨步才换区，手感稳得多。
    this.zone = 1;
    this.zoneX = 0;
    this.lastRel = 0;
  }

  // 三个分区中心（米）。球桌半宽 0.7625，取三分点，保证球拍始终在台面覆盖范围内。
  var ZONE_X = [-0.51, 0, 0.51];
  var ZONE_ENTER = 0.42;   // 跨出 0.42 个肩宽才换区
  var ZONE_BACK = 0.26;    // 回到 0.26 以内才回中（滞回，防抖）
  var ZONE_LIMIT = 0.86;   // 横向硬边界：略大于桌半宽，够着边线就停
  var DEPTH_DEAD = 0.05;   // 前后死区：这么点深度变化当没动

  BodyTracker.prototype.reset = function () {
    this.baseTorso = null; this.baseDepth = null; this.feetBase = null; this.smoothStance = [0, 0, 0];
    this.zone = 1; this.zoneX = 0; this.lastRel = 0;
  };

  function conf(pose, i) { return pose[i] && pose[i][2] > 0.15; }

  function avgValidPoints(pose, indices) {
    var sx = 0, sy = 0, n = 0;
    for (var i = 0; i < indices.length; i++) {
      var pt = pose[indices[i]];
      if (pt && pt[2] > 0.15 && isFinite(pt[0]) && isFinite(pt[1]) && (pt[0] !== 0 || pt[1] !== 0)) {
        sx += pt[0]; sy += pt[1]; n++;
      }
    }
    return n ? [sx / n, sy / n] : null;
  }

  BodyTracker.prototype.read = function (frame, calib, dt) {
    var empty = { ok: false, leanX: 0, leanForward: 0, weightShift: 0,
                  stanceOffset: [0, 0, 0], arm: null, skeletonMode: 'body17' };
    if (!frame || !frame.ok || !frame.pose17) return empty;
    var p = frame.pose17, C = K.COCO;
    var p26 = frame.pose26 || null, H = K.HALPE26 || {};
    var skeletonMode = p26 ? 'rtmpose21' : 'body17';
    if (!conf(p, C.L_SHOULDER) || !conf(p, C.R_SHOULDER) ||
        !conf(p, C.L_HIP) || !conf(p, C.R_HIP)) return empty;

    var sc = [(p[C.L_SHOULDER][0] + p[C.R_SHOULDER][0]) / 2,
              (p[C.L_SHOULDER][1] + p[C.R_SHOULDER][1]) / 2];
    var hc = [(p[C.L_HIP][0] + p[C.R_HIP][0]) / 2,
              (p[C.L_HIP][1] + p[C.R_HIP][1]) / 2];
    var sw = Math.max(0.05, Math.hypot(
      p[C.L_SHOULDER][0] - p[C.R_SHOULDER][0],
      p[C.L_SHOULDER][1] - p[C.R_SHOULDER][1]));

    var neckPt = (p26 && H.NECK !== undefined && conf(p26, H.NECK)) ? p26[H.NECK] : null;
    var pelvisPt = (p26 && H.PELVIS !== undefined && conf(p26, H.PELVIS)) ? p26[H.PELVIS] : null;
    var headPt = (p26 && H.HEAD !== undefined && conf(p26, H.HEAD)) ? p26[H.HEAD] : null;
    var feetCenter = p26
      ? (avgValidPoints(p26, [20, 21, 22, 23, 24, 25]) || avgValidPoints(p26, [15, 16]))
      : avgValidPoints(p, [C.L_ANKLE, C.R_ANKLE]);

    if (neckPt) sc = [sc[0] * 0.65 + neckPt[0] * 0.35, sc[1] * 0.65 + neckPt[1] * 0.35];
    if (pelvisPt) hc = [hc[0] * 0.55 + pelvisPt[0] * 0.45, hc[1] * 0.55 + pelvisPt[1] * 0.45];
    var torsoX = sc[0] - hc[0];
    var torsoY = sc[1] - hc[1];

    // 前倾：肩深度相对髋深度变近 = 身体往前压（21 点模式结合颈部与骨盆深度更抗抖）
    var r = frame.ranges || [];
    var r26 = frame.ranges26 || [];
    function avg2(a, b) {
      var x = r[a], y = r[b];
      if (x === null || x === undefined || y === null || y === undefined) return null;
      if (!isFinite(x) || !isFinite(y)) return null;
      return (x + y) / 2;
    }
    var dS = avg2(C.L_SHOULDER, C.R_SHOULDER);
    var dH = avg2(C.L_HIP, C.R_HIP);
    if (p26 && H.NECK !== undefined && typeof r26[H.NECK] === 'number' && isFinite(r26[H.NECK])) {
      dS = dS !== null ? (dS * 0.65 + r26[H.NECK] * 0.35) : r26[H.NECK];
    }
    if (p26 && H.PELVIS !== undefined && typeof r26[H.PELVIS] === 'number' && isFinite(r26[H.PELVIS])) {
      dH = dH !== null ? (dH * 0.55 + r26[H.PELVIS] * 0.45) : r26[H.PELVIS];
    }
    var depthDelta = (dS !== null && dH !== null) ? (dH - dS) : null;
    if (this.baseTorso === null) { this.baseTorso = [torsoX, torsoY]; this.baseDepth = depthDelta; }

    var leanX = (torsoX - this.baseTorso[0]) / sw;
    var leanForward = 0;
    if (depthDelta !== null && this.baseDepth !== null) {
      var scale = Math.abs(this.baseDepth) > 20 ? 0.001 : 1.0;
      leanForward = (depthDelta - this.baseDepth) * scale * 2.0;
    } else {
      leanForward = (torsoY - this.baseTorso[1]) / sw * 0.5;
    }
    leanForward = V.clamp(leanForward, -1, 1);
    leanX = V.clamp(leanX, -1, 1);

    // 身体带动球拍基准：重心右移 -> 拍基准右移；前压 -> 拍更靠近球台
    var target = [leanX * 0.16, Math.abs(leanX) * -0.02, -leanForward * 0.12];
    var alpha = 0.18;
    for (var i = 0; i < 3; i++) {
      this.smoothStance[i] += (target[i] - this.smoothStance[i]) * alpha;
    }

    // 持拍手臂：肩 -> 肘 -> 腕（世界坐标，供第一视角只画这一条手臂）
    var side = this.part === 'right'
      ? { s: C.R_SHOULDER, e: C.R_ELBOW, w: C.R_WRIST }
      : { s: C.L_SHOULDER, e: C.L_ELBOW, w: C.L_WRIST };
    var base = (calib && calib.base) ? calib.base : { cx: sc[0], cy: sc[1], sw: sw };
    var home = K.PADDLE_HOME;
    function toWorld(q) {
      return [
        V.clamp(home[0] + (q[0] - base.cx) / Math.max(0.05, base.sw) * 0.62, -1.2, 1.2),
        V.clamp(home[1] + (base.cy - q[1]) / Math.max(0.05, base.sw) * 0.48,
                K.TABLE.HEIGHT - 0.20, K.TABLE.HEIGHT + 0.95),
        home[2] + 0.22
      ];
    }
    var arm = {
      shoulder: toWorld(p[side.s]),
      elbow: conf(p, side.e) ? toWorld(p[side.e]) : null,
      wrist: conf(p, side.w) ? toWorld(p[side.w]) : null
    };

    var walkX = (p26 && feetCenter) ? (hc[0] * 0.65 + feetCenter[0] * 0.35) : hc[0];
    if (!this.feetBase) this.feetBase = { x: walkX, y: hc[1], depth: dH, shoulder: sw };
    var baseFeet = this.feetBase;
    var depthMove = dH !== null && baseFeet.depth !== null
      ? (dH - baseFeet.depth) * (baseFeet.depth > 20 ? 0.001 : 1)
      : (baseFeet.shoulder / sw - 1) * 1.4;
    var delta = [walkX - baseFeet.x, 0];
    var rel = delta[0] / Math.max(0.05, baseFeet.shoulder);
    this.lastRel = rel;

    // 横向：三分区 + 滞回。只认"明确跨了一步"，不认站着晃。
    if (this.zone === 1) {
      if (rel < -ZONE_ENTER) this.zone = 0;
      else if (rel > ZONE_ENTER) this.zone = 2;
    } else if (this.zone === 0) {
      if (rel > ZONE_ENTER) this.zone = 2;
      else if (rel > -ZONE_BACK) this.zone = 1;
    } else {
      if (rel < -ZONE_ENTER) this.zone = 0;
      else if (rel < ZONE_BACK) this.zone = 1;
    }
    if (this.zoneX === 0 && this.zone === 1 && !this.zoneInit) {
      this.zoneInit = true;         // 首次落在中区，直接对齐，不做过渡
    }
    this.zoneX += (ZONE_X[this.zone] - this.zoneX) * 0.30;

    // 纵向：先扣死区再降增益，原来 1.85 倍太灵敏，稍微一倾就冲到台前。
    var dm = Math.abs(depthMove) < DEPTH_DEAD ? 0 : depthMove;
    var zTarget = NS.court.HOME + dm * 0.85 - leanForward * 0.06;

    return {
      locomotion: {
        x: V.clamp(this.zoneX, -ZONE_LIMIT, ZONE_LIMIT),
        z: V.clamp(zTarget, 1.30, 2.52),
        depth: depthMove, imageDelta: delta,
        zone: this.zone, zoneRel: rel
      },
      ok: true, leanX: leanX, leanForward: leanForward,
      weightShift: (p[C.L_HIP][0] - p[C.R_HIP][0]) / sw,
      stanceOffset: V.copy3(this.smoothStance),
      shoulderWidth: sw, shoulderCenter: sc, hipCenter: hc,
      arm: arm,
      skeletonMode: skeletonMode,
      head: headPt ? headPt.slice(0, 2) : null,
      neck: neckPt ? neckPt.slice(0, 2) : null,
      pelvis: pelvisPt ? pelvisPt.slice(0, 2) : null,
      feetCenter: feetCenter
    };
  };

  NS.bodyTracker = { BodyTracker: BodyTracker };
  if (typeof module !== 'undefined' && module.exports) module.exports = NS.bodyTracker;
})(typeof globalThis !== 'undefined' ? globalThis : this);
