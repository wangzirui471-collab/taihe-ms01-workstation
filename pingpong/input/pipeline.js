/* 体感乒乓 · 输入装配
 * raw 帧 -> 帧解析 -> 标定 -> 手部/身体追踪 -> 球拍目标 -> Match
 * 这是输入层唯一的对外出口：渲染层完全不需要知道骨骼格式。
 */
;(function (G) {
  'use strict';
  var NS = (G.PP = G.PP || {});
  var V = NS.physics;
  var COCO = NS.constants.COCO;
  var F = NS.frame;
  var S = NS.source;
  var C = NS.calibrator;
  var H = NS.handTracker;
  var B = NS.bodyTracker;
  var Court = NS.court;

  /* 发球旋向：展开发球手往哪边挥，就发哪种旋。
   * 位移单位是肩宽，up 为向上为正（已经把图像 y 轴翻过来）。
   * 斜向自动组合成 上/下 + 左/右；几乎不动就是不转。
   */
  function serveVariantFromSwipe(dx, up) {
    var vertical = up >= .22 ? 'topspin' : up <= -.20 ? 'backspin' : '';
    var horizontal = dx <= -.24 ? 'leftspin' : dx >= .24 ? 'rightspin' : '';
    if (vertical && horizontal) return vertical + '-' + horizontal;
    return vertical || horizontal || 'plain';
  }

  function Pipeline(opts) {
    opts = opts || {};
    this.match = opts.match;
    if (!this.match) throw new Error('Pipeline 需要 match 实例');
    this.part = opts.part || 'right';
    this.mirror = !!opts.mirror;
    this.autoServeGesture = !!opts.autoServeGesture;
    // 180 ms 没新帧才判"掉线"：原来 300 ms 会让丢一两帧时球拍僵在原地，手感发黏。
    this.hub = new S.PoseHub({ holdMs: opts.holdMs || 180 });
    this.calib = new C.Calibrator(opts.calibrator || {});
    this.hand = new H.HandTracker({ part: this.part });
    this.body = new B.BodyTracker({ part: this.part });
    this.freeHand = new H.HandTracker({ part: this.part === 'right' ? 'left' : 'right' });
    this.strokeFits = {};
    this.recording = null;
    this.currentSide = 'forehand';
    this.previousRelative = null;
    this.swingVelocity = [0, 0, 0];
    this.technique = 'block';
    this.techniqueHold = 0;
    this.assistMotion = null;
    /* 左右修正。MS01 采集端 rotation=180、mirror_display_only=false，
     * 画面横向和玩家真实左右是反的：人往自己右边走，画面里往左走。
     * flipX 只翻坐标、不动左右手标签（mirror 会换标签，那是给外部镜像视频源用的），
     * 所以修正走位方向的同时，右手还是右手、左手还是左手。
     * 默认开着；界面上「左右镜像」按钮可以临时关掉。 */
    this.frameOpts = { mirror: this.mirror, flipX: opts.flipX !== false };
    this.pending = null;
    this.inbox = [];
    this.stanceFrames = 0;
    this.lastGood = null;
    this.lastGoodAt = 0;
    // 最近一次真正检测到人体的时间：相机够不到人时 UI 要能说出实话，而不是干等标定。
    this.lastBodyAt = 0;
    this.lastOut = null;
    this.freeHistory = [];
    this.serveVariant = 'plain';
    this.servePending = null;
    var self = this;
    this.hub.onFrame(function (raw) {
      self.inbox.push({ raw: raw, time: Date.now() });
      if (self.inbox.length > 8) self.inbox.shift();
    });
  }

  /* 挥拍动作的判定阈值，集中放这里方便现场标定后微调。
   * 改之前先想清楚相邻动作的界线，这几个数是互相咬合的。 */
  Pipeline.GESTURE = {
    smashSpeed: 2.10,          // 上挥到这个速度就算扣杀
    smashTravel: .85,          // 0.12s 窗口内位移超过这个且在上抬，也算扣杀
    driveSpeed: .55,           // 横向速度下限，低于这个不算快攻
    driveFlat: .70,            // 竖向速度不超过横向的这个比例，才认成横向挥拍
    backhandSmashSpeed: 1.60,  // 反手位幅度小，门槛放低
    topspinSpeed: .55          // 慢挥上抬的下限，再慢就是挡球
  };

  Pipeline.prototype.use = function (source) {
    this.hub.use(source);
    this.pending = this.lastGood = this.lastOut = null;
    this.inbox.length = 0;
    this.lastGoodAt = 0;
    this.recalibrate();
  };
  Pipeline.prototype.status = function () { return this.hub.status(); };
  Pipeline.prototype.recalibrate = function () {
    this.calib.reset(); this.hand.reset(); this.body.reset(); this.freeHand.reset();
    this.inbox.length = 0;
    this.stanceFrames = 0;
    this.recording = this.previousRelative = this.lastOut = null;
    this.swingVelocity = [0, 0, 0];
    this.technique = 'block';
    this.techniqueHold = 0;
    this.assistMotion = null;
    this.freeHistory.length = 0;
    this.serveVariant = 'plain';
    this.servePending = null;
  };

  /* 发球手势只上报一次，由页面决定是脚本发球还是抛球后实际挥拍。 */
  Pipeline.prototype.takeServe = function () {
    var pending = this.servePending;
    this.servePending = null;
    return pending;
  };

  Pipeline.prototype.setPart = function (part) {
    this.part = part === 'left' ? 'left' : 'right';
    this.hand.part = this.body.part = this.part;
    this.freeHand.part = this.part === 'right' ? 'left' : 'right';
    this.currentSide = 'forehand';
    this.strokeFits = {};
    this.recalibrate();
  };

  Pipeline.prototype.captureStroke = function (side) {
    if (!this.calib.isReady() || !this.lastOut || !this.lastOut.hand || !this.lastOut.hand.ok) return false;
    this.recording = { side: side === 'backhand' ? side : 'forehand', samples: [] };
    return true;
  };

  Pipeline.prototype.recordSample = function (state, lateral) {
    var record = this.recording;
    if (!record) return;
    var value = [state.normal[0], state.normal[1], lateral];
    var first = record.samples[0];
    if (first && (Math.hypot(value[0]-first[0], value[1]-first[1]) > .17 || Math.abs(value[2]-first[2]) > .18)) {
      record.samples.length = 0;
    }
    record.samples.push(value);
    if (record.samples.length < 12) return;
    var fitted = value.map(function (_, axis) {
      return record.samples.reduce(function (sum, sample) { return sum + sample[axis]; }, 0) / record.samples.length;
    });
    this.strokeFits[record.side] = fitted;
    this.recording = null;
  };

  Pipeline.prototype.requestServe = function () {
    var out = this.lastOut;
    if (!out || !out.position || !out.hand || !out.hand.ok) return false;
    return this.tossFrom(out.tossPosition || out.position);
  };

  Pipeline.prototype.tossFrom = function (position) {
    var x = V.clamp(position[0], -.69, .69);
    if (Math.abs(position[0] - x) > .22 || position[2] > 2.05) return false;
    return this.match.beginPlayerServe([x, V.clamp(position[1], .97, 1.27), Math.max(1.39,position[2])]);
  };

  Pipeline.prototype.readAssistGesture = function (frame, body, dt, time) {
    var pose = frame.pose17, left = this.part === 'left';
    var wristIndex = left ? COCO.L_WRIST : COCO.R_WRIST;
    var shoulderIndex = left ? COCO.L_SHOULDER : COCO.R_SHOULDER;
    var hand = frame.hands[this.part];
    var skeletalWrist = body.arm?.wrist ? pose[wristIndex] : null;
    var wrist = skeletalWrist || (hand?.valid.includes(0) ? hand.points[0] : null);
    if (!body.ok || !wrist || !Number.isFinite(wrist[0]) || !Number.isFinite(wrist[1])) {
      this.assistMotion = null;
      return null;
    }

    // 距离以肩宽为单位。相对肩中心的轨迹会滤掉整体走位。
    var width = body.shoulderWidth, center = body.shoulderCenter;
    var wingSign = Math.sign(pose[shoulderIndex][0] - center[0]) || (left ? 1 : -1);
    var lateral = (wrist[0] - center[0]) * wingSign / width;
    var x = (wrist[0] - center[0]) / width;
    var y = (center[1] - wrist[1]) / width;
    var ranges = frame.ranges, wristDepth = ranges[wristIndex], shoulderDepth = ranges[shoulderIndex];
    var hasDepth = !!skeletalWrist && Number.isFinite(wristDepth) && Number.isFinite(shoulderDepth);
    var depthScale = shoulderDepth > 20 ? .001 : 1;
    var depth = hasDepth ? (shoulderDepth - wristDepth) * depthScale / .42 : 0;
    var side = lateral < -.10 ? 'backhand' : 'forehand';
    if (hand && hand.ageMs <= 130 && [0, 5, 17].every(function (i) { return hand.valid.includes(i); })) {
      var heel = hand.points[0], index = hand.points[5], pinky = hand.points[17];
      var ix = index[0] - heel[0], iy = index[1] - heel[1];
      var px = pinky[0] - heel[0], py = pinky[1] - heel[1];
      var area = (ix * py - iy * px) * wingSign;
      var palmSize = Math.hypot(ix, iy) * Math.hypot(px, py);
      if (palmSize > .0002 && area < -.27 * palmSize && lateral < .43) side = 'backhand';
    }

    var track = this.assistMotion;
    if (!track || time - track.time > 220 || track.person !== frame.personId ||
        track.skeletal !== !!skeletalWrist || track.depth !== hasDepth) {
      track = this.assistMotion = { history:[], elapsed:0, last:null, hold:0,
        person:frame.personId, skeletal:!!skeletalWrist, depth:hasDepth, side:side };
    }
    track.time = time;
    track.elapsed += dt;
    var recent = track.history;
    var previous = recent[recent.length - 1];
    var alpha = Math.min(1, 1 - Math.exp(-dt / .018));
    var p = previous
      ? [x, y, depth].map(function (value, i) { return previous.p[i] + (value - previous.p[i]) * alpha; })
      : [x, y, depth];
    recent.push({ at:track.elapsed, p:p });
    while (recent.length > 1 && recent[1].at <= track.elapsed - .12) recent.shift();
    var duration = track.elapsed - recent[0].at;
    var displacement = V.sub(p, recent[0].p);
    var travel = V.len(displacement);
    var speed = duration >= .045 ? travel / duration : 0;
    var vertical = speed ? displacement[1] / duration : 0;
    var horizontal = speed ? displacement[0] / duration : 0;
    // 留一份原始判据，调阈值和现场排障时直接看数，不用重算。
    this.lastMetrics = { speed:speed, travel:travel, vertical:vertical, horizontal:horizontal, duration:duration };
    var kind = 'block';
    /* 动作优先级：往下切、横向快攻、快速扣杀、慢速上挥拉球、不动挡球。
     * 单位是"肩宽/秒"。这几个数要一起调，单改一个会把相邻动作吞掉：
     *   静止 0 | 慢挥 1~2 | 中速 3~4 | 快挥 6~10
     * 切球按需求优先于一切（往下就是切球），所以放在最前面且不受速度限制；
     * 快攻必须在扣杀之前，否则快速横挥会被当成扣杀，快攻永远打不出来。 */
    var G = Pipeline.GESTURE;
    var fast = speed >= G.smashSpeed || (travel > G.smashTravel && vertical >= .30);
    if (vertical <= -.40 && -vertical >= speed * .45) kind = 'cut';
    else if (Math.abs(horizontal) >= G.driveSpeed && Math.abs(vertical) <= Math.abs(horizontal) * G.driveFlat) kind = 'drive';
    else if (fast) kind = 'smash';
    else if (side === 'backhand' && speed >= G.backhandSmashSpeed && vertical >= .10) kind = 'smash';
    else if (speed >= G.topspinSpeed) kind = 'topspin';
    if (kind !== 'block') {
      // 挥拍可以早于触球，短暂保留动作并避免跨胸时突然换正反手。
      var startsSwing = !track.last || track.elapsed > track.hold;
      if (startsSwing) track.side = side;
      if (startsSwing || kind === 'cut' || kind === 'smash' || track.last.kind !== 'smash') {
        track.last = { kind:kind, side:track.side, speed:speed };
        track.hold = track.elapsed + .16;
      }
    }
    return track.elapsed <= track.hold && track.last ? track.last : { kind:'block', side:side, speed:speed };
  };

  Pipeline.prototype.step = function (dt) {
    this.hub.tick();
    var frames = this.inbox.splice(0);
    if (this.pending) {
      frames.push({ raw:this.pending, time:Date.now() });
      this.pending = null;
    }
    for (var sample of frames) {
      var frame = F.parseFrame(sample.raw, this.frameOpts);
      if (!frame.ok) { this.lastParseError = frame.reason; continue; }
      this.lastGood = frame;
      this.sensorStep = this.lastGoodAt ? V.clamp((sample.time - this.lastGoodAt) / 1000 || dt, 1/120, .06) : dt;
      this.lastGoodAt = sample.time;
      var state = this.hand.read(frame, this.sensorStep);
      var free = this.freeHand.read(frame, this.sensorStep);
      // 标定只要求"看得见一只手"：现场常常只抬起发球手，或者持拍手贴在身侧，
      // 以前只认持拍手，标定永远卡在 0%，后面发球/走位整条链都不成立。
      this.calib.update(frame, state.ok ? state : (free.ok ? free : null));
      var body = this.body.read(frame, this.calib, this.sensorStep);
      if (body.ok) this.lastBodyAt = sample.time;
      if (body.ok) this.stanceFrames = Math.min(12, this.stanceFrames + 1);
      else if (this.stanceFrames < 12) this.stanceFrames = 0;
      var stance = body.locomotion || { x: 0, z: Court.HOME };
      var world = this.calib.map(frame, state.ok ? state : null, this.sensorStep, body.locomotion);
      var relative = [world[0], world[1] + body.stanceOffset[1], world[2] - Court.HOME];
      var position = [stance.x + relative[0], relative[1], stance.z + relative[2]];
      /* 抛球点：任一只手可见就能算。
       * 原来必须非持拍手可见，现场经常是"只抬起发球手、另一只手放身侧"，
       * 或者红外里另一只手被躯干挡住——那种情况 tossPosition 一直是 null，
       * 发球判定整条链直接不成立，表现就是"手怎么动都没反应"。 */
      var tossPosition = null;
      if (this.calib.base && (free.ok || state.ok)) {
        var shoulder = Math.max(.05, this.calib.base.sw);
        var handX = free.ok ? free.cx : state.cx;
        var handY = free.ok ? free.cy : state.cy;
        var refX = state.ok ? state.cx : this.calib.base.cx;
        var refY = state.ok ? state.cy : this.calib.base.cy;
        tossPosition = [position[0] + (handX - refX) / shoulder * .62,
          position[1] + (refY - handY) / shoulder * .48, position[2]];
      }
      // 发球准备阶段记录非持拍手的轨迹：抛球瞬间取最高点，得到"往哪边展手"。
      var readyServe = this.match.rules.state === 'ready' && this.match.rules.server === 'player';
      if (readyServe && body.ok && this.calib.base) {
        var freeWrist = this.part === 'right' ? COCO.L_WRIST : COCO.R_WRIST;
        var freePoint = free.ok ? [free.cx, free.cy]
          : (frame.pose17 && frame.pose17[freeWrist]) || null;
        if (freePoint && isFinite(freePoint[0]) && isFinite(freePoint[1])) {
          var span = Math.max(.05, body.shoulderWidth || this.calib.base.sw);
          this.freeHistory.push({
            t: sample.time,
            x: (freePoint[0] - body.shoulderCenter[0]) / span,
            y: (body.shoulderCenter[1] - freePoint[1]) / span
          });
          while (this.freeHistory.length > 1 && this.freeHistory[1].t <= sample.time - .55) {
            this.freeHistory.shift();
          }
        }
      }
      var target = this.hand.paddleTarget(state, position);
      target.assistTechnique = this.readAssistGesture(frame, body, this.sensorStep, sample.time);
      var calibrated = this.calib.isReady();
      if (state.ok && calibrated) {
        var lateral = relative[0] * (this.part === 'left' ? -1 : 1);
        this.recordSample(state, lateral);
        var fh = this.strokeFits.forehand, bh = this.strokeFits.backhand;
        var split = fh && bh && fh[2] - bh[2] > .12 ? (fh[2] + bh[2]) * .5 : -.085;
        if (lateral > split + .055) this.currentSide = 'forehand';
        if (lateral < split - .055) this.currentSide = 'backhand';
        var fit = this.strokeFits[this.currentSide];
        var normal = state.normal.slice();
        if (fit) {
          normal[0] -= fit[0];
          normal[1] -= fit[1];
        }
        var len = V.len(normal);
        target.n = normal.map(function (component) { return component / len; });
        if (this.previousRelative) {
          this.swingVelocity = relative.map(function (value, axis) {
            var velocity = (value - this.previousRelative[axis]) / Math.max(this.sensorStep, 1/120);
            return (velocity * .66 + this.swingVelocity[axis] * .34);
          }, this);
        }
        this.previousRelative = relative;
        var kind = Court.classify(this.swingVelocity, target.n, relative[1], stance.z);
        this.techniqueHold = Math.max(0, this.techniqueHold - this.sensorStep);
        if (kind !== 'block' || !this.techniqueHold) {
          this.technique = kind;
          this.techniqueHold = kind === 'block' ? 0 : .095;
        }
        target.relative = relative;
        target.technique = { kind: this.technique, side: this.currentSide, speed: V.len(this.swingVelocity) };
        target.spinBias = [
          V.clamp((Court.PROFILES[this.technique].spin * -1) / 90, -1.8, 1.8),
          V.clamp(target.n[0] * .27, -.4, .4),
          V.clamp(state.spinBias[2] * .42, -.48, .48)
        ];
      } else {
        this.previousRelative = null;
        this.swingVelocity = [0, 0, 0];
      }

      /* 发球触发：看到发球手就发，不再要求"上抬后回落"的抛球手势。
       * 原判据要求掌心每秒移动半个画面高度、向上分量过 45%、抬到顶还要回落 2%，
       * 现场几乎做不出来 —— 自动发球开着也永远发不出去，用户感觉是"手完全没反应"。
       * 现在只要非持拍手被稳定跟踪到（free.ok）就发出，旋向仍由最近 0.55s 的
       * 展手方向决定：往上上旋、往下下旋、往左左侧旋、往右右侧旋，斜向自动组合。 */
      if (this.autoServeGesture && calibrated && readyServe && tossPosition) {
        var history = this.freeHistory, first = history[0], peak = history[0];
        for (var h = 1; h < history.length; h++) if (history[h].y > peak.y) peak = history[h];
        this.serveVariant = serveVariantFromSwipe(
          first && peak ? peak.x - first.x : 0,
          first && peak ? peak.y - first.y : 0);
        this.servePending = { variant: this.serveVariant, position: tossPosition, at: sample.time };
        this.freeHistory.length = 0;
      }
      target.serveVariant = this.serveVariant;
      this.lastOut = {
        frame: frame, hand: state, body: body, stance: stance,
        position: position, tossPosition: tossPosition, target: target,
        serveVariant: this.serveVariant,
        stanceReady:this.stanceFrames >= 12, stanceProgress:this.stanceFrames / 12,
        calibrated: calibrated, calibrationProgress: this.calib.progress()
      };
    }
    if (this.lastOut && Date.now() - this.lastGoodAt < 260) return this.lastOut;
    return {
      frame: null, hand: null, body: null, stance: null, position: null,
      target: null, serveVariant: this.serveVariant, stanceReady:false, stanceProgress:0,
      calibrated: this.calib.isReady(), calibrationProgress: this.calib.progress()
    };
  };

  NS.pipeline = { Pipeline: Pipeline, serveVariantFromSwipe: serveVariantFromSwipe,
    GESTURE: Pipeline.GESTURE };
  if (typeof module !== 'undefined' && module.exports) module.exports = NS.pipeline;
})(typeof globalThis !== 'undefined' ? globalThis : this);
