/* 体感乒乓 · 感知台原始帧解析
 *
 * 输入来自红外感知台 outputs/local_<pid>/latest_keypoints.json：
 *   {stale, people:[{id, pose33|pose17, range33|range17}], hands21:[...]}
 *
 * 关键坑（已在 FPS 项目踩过，这里一次性避开）：
 *  - 33 点的置信度在第 4 位 a[3]，第 3 位是 z；17 点第 3 位才是置信度
 *  - hands21 的 points 是 21x[x,y,score]，第 3 位是**置信度不是深度**
 *  - 深度只存在 range17 / range33 里，元素可能是 dict{valid,meters,raw_value}
 *  - 只认深度最近的人，且用"最近参考"门限挡住后面的人
 */
;(function (G) {
  'use strict';
  var NS = (G.PP = G.PP || {});
  var K = NS.constants;

  function rangeValue(item) {
    if (item === null || item === undefined) return null;
    if (typeof item === 'number') return item;
    if (typeof item === 'object') {
      if (item.valid === false) return null;
      if (item.meters !== undefined && item.meters !== null) return Number(item.meters);
      if (item.raw_value !== undefined && item.raw_value !== null) return Number(item.raw_value);
    }
    return null;
  }

  function median(arr) {
    if (!arr.length) return null;
    var a = arr.slice().sort(function (x, y) { return x - y; });
    return a[Math.floor(a.length / 2)];
  }

  function personDepth(person) {
    if (Array.isArray(person.range26) && person.range26.length >= 26) {
      var vals26 = [];
      for (var k = 5; k < 26; k++) {
        var v26 = rangeValue(person.range26[k]);
        if (v26 !== null && isFinite(v26)) vals26.push(v26);
      }
      if (vals26.length) return median(vals26);
    }
    var ranges = person.range33 || person.range17 || person.range || [];
    var vals = [];
    for (var i = 0; i < ranges.length; i++) {
      var v = rangeValue(ranges[i]);
      if (v !== null && isFinite(v)) vals.push(v);
    }
    return median(vals);
  }

  function to26(person, mirror) {
    var arr = person && person.pose26;
    if (!Array.isArray(arr) || arr.length < 26) return null;
    var out = [];
    for (var i = 0; i < 26; i++) {
      // 屏蔽 0..4 面部五官点，仅保留 17 头部点与 5..25 躯干四肢脚部 21 点
      if (i <= 4) {
        out.push([0, 0, 0]);
        continue;
      }
      var a = arr[i];
      if (!a) return null;
      var x = Number(a[0]), y = Number(a[1]);
      var confAt = a.length >= 4 ? 3 : 2;
      var c = a.length > confAt ? Number(a[confAt]) : 1.0;
      if (mirror) x = 1 - x;
      out.push([x, y, isFinite(c) ? c : 1.0]);
    }
    return out;
  }

  function toRanges26(person) {
    var r = (person && (person.range26 || person.range)) || [];
    var out = [];
    for (var i = 0; i < 26; i++) {
      if (i <= 4) {
        out.push(null);
        continue;
      }
      out.push(i < r.length ? rangeValue(r[i]) : null);
    }
    return out;
  }

  function to17(person, mirror) {
    if (Array.isArray(person.pose26) && person.pose26.length >= 26) {
      var p26 = to26(person, mirror);
      return p26 ? p26.slice(0, 17) : null;
    }
    var p17 = person.pose17 || person.keypoints;
    var arr, idx, confAt;
    if (Array.isArray(p17) && p17.length >= 17 && p17.length < 33) {
      arr = p17; idx = null; confAt = 2;
    } else {
      arr = person.pose33 || p17;
      if (!Array.isArray(arr) || arr.length < 33) return null;
      idx = K.MAP33_TO17; confAt = 3;
    }
    var out = [];
    var n = idx ? idx.length : 17;
    for (var i = 0; i < n; i++) {
      var a = arr[idx ? idx[i] : i];
      if (!a) return null;
      var x = Number(a[0]), y = Number(a[1]);
      var c = a.length > confAt ? Number(a[confAt]) : 1.0;
      if (mirror) x = 1 - x;
      out.push([x, y, isFinite(c) ? c : 1.0]);
    }
    return out;
  }

  function toRanges(person, use33) {
    var r = (use33 ? person.range33 : person.range17) || person.range || [];
    var out = [];
    var map = use33 ? K.MAP33_TO17 : null;
    for (var i = 0; i < 17; i++) {
      var src = map ? map[i] : i;
      out.push(src < r.length ? rangeValue(r[src]) : null);
    }
    return out;
  }

  var nearRef = null, nearTs = 0;

  function pickNearest(people, now, opts) {
    opts = opts || {};
    var maxRatio = opts.maxRatio || 1.6;
    var ttl = opts.refTtl || 3.0;
    var best = null, bestD = null;
    for (var i = 0; i < people.length; i++) {
      var d = personDepth(people[i]);
      if (d === null) continue;
      if (bestD === null || d < bestD) { best = people[i]; bestD = d; }
    }
    if (bestD === null) return null;
    if (nearRef === null || now - nearTs > ttl) { nearRef = bestD; nearTs = now; }
    if (bestD > nearRef * maxRatio) return null;   // 只剩后面的人，保持上一帧
    if (bestD < nearRef) { nearRef = bestD; nearTs = now; }
    return best;
  }

  /* 解析成一帧统一的内部结构 */
  function parseFrame(raw, opts) {
    opts = opts || {};
    var now = opts.now || (Date.now() / 1000);
    if (!raw || raw.stale) return { ok: false, reason: 'stale', t: now };
    var people = raw.people || [];
    if (!people.length) return { ok: false, reason: 'no_people', t: now };

    var target = opts.personId !== undefined && opts.personId !== null
      ? people.filter(function (p) { return p.id === opts.personId; })[0]
      : pickNearest(people, now, opts);
    if (!target) return { ok: false, reason: 'no_target', t: now };

    var use26 = Array.isArray(target.pose26) && target.pose26.length >= 26;
    var use33 = !use26 && Array.isArray(target.pose33) && target.pose33.length >= 33;
    var flip = !!(opts.mirror || opts.flipX);
    var pose26 = use26 ? to26(target, flip) : null;
    var pose = pose26 ? pose26.slice(0, 17) : to17(target, flip);
    if (!pose) return { ok: false, reason: 'bad_pose', t: now };
    var ranges26 = pose26 ? toRanges26(target) : null;
    var ranges = ranges26 ? ranges26.slice(0, 17) : toRanges(target, use33);

    var hands = {};
    var hs = raw.hands21 || [];
    for (var i = 0; i < hs.length; i++) {
      var h = hs[i];
      if (!h || !h.points || h.points.length < 21) continue;
      if (h.person_id !== undefined && h.person_id !== null && target.id !== undefined
          && h.person_id !== target.id) continue;
      var part = h.part;
      if (part !== 'left' && part !== 'right') {
        /* 采集端会把"没对上身体腕点"的手标成 unassigned（红外里手贴着身体、
         * 手臂和躯干同温时，身体模型经常给不出腕点）。以前这里直接 continue，
         * 结果是画面里明明画出了 21 点手，游戏却一只都收不到。
         * 现在用肩线判断手在身体哪一侧：肩宽向量由左肩指向右肩，
         * 手落在向量正方向就是右手。旋转 180°、镜像都不影响。 */
        var hp = h.points[0] || h.points[9] || null;
        var ls = pose[5], rs = pose[6];
        if (hp && ls && rs && ls[2] >= 0.15 && rs[2] >= 0.15) {
          var svx = rs[0] - ls[0], svy = rs[1] - ls[1];
          var hvx = hp[0] - (ls[0] + rs[0]) / 2, hvy = hp[1] - (ls[1] + rs[1]) / 2;
          part = (hvx * svx + hvy * svy) >= 0 ? 'right' : 'left';
        } else {
          part = opts.playerPart || 'right';
        }
      } else if (opts.mirror) part = part === 'left' ? 'right' : 'left';
      if (hands[part]) continue;
      var valid = Array.isArray(h.valid_indices)
        ? h.valid_indices.filter(function (x) { return Number.isInteger(x) && x >= 0 && x < 21; })
        : [0,1,2,3,4,5,6,7,8,9,10,11,12,13,14,15,16,17,18,19,20].slice();
      var pts = [];
      for (var j = 0; j < 21; j++) {
        var q = h.points[j] || [0, 0, 0];
        pts.push([Number(q[0]), Number(q[1]), q.length > 2 ? Number(q[2]) : 1]);
      }
      if (opts.mirror || opts.flipX) for (var m = 0; m < 21; m++) pts[m][0] = 1 - pts[m][0];
      hands[part] = {
        part: part, points: pts, valid: valid,
        state: h.state || 'observed',
        ageMs: h.age_ms || 0,
        quality: (h.state === 'observed') ? 1.0 : 0.6
      };
    }

    return {
      ok: true, t: now, reason: '',
      personId: target.id,
      depth: personDepth(target),
      pose17: pose,
      ranges: ranges,
      pose26: pose26,
      ranges26: ranges26,
      skeletonMode: pose26 ? 'rtmpose21' : 'body17',
      hands: hands,
      mirror: !!opts.mirror
    };
  }

  NS.frame = {
    parseFrame: parseFrame,
    to17: to17,
    to26: to26,
    toRanges: toRanges,
    toRanges26: toRanges26,
    personDepth: personDepth,
    pickNearest: pickNearest,
    rangeValue: rangeValue,
    resetNearest: function () { nearRef = null; nearTs = 0; }
  };
  if (typeof module !== 'undefined' && module.exports) module.exports = NS.frame;
})(typeof globalThis !== 'undefined' ? globalThis : this);
