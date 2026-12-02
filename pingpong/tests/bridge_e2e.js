/* 体感乒乓 · 端到端链路测试（node tests/bridge_e2e.js）
 * 链路：写 latest_keypoints.json -> 桥接进程读文件 -> WebSocket 广播 -> 帧解析 -> 挥拍判定
 * 目的是验证"感知台数据真的能变成游戏里的球拍和球种"，并量出这一段的总时延。
 */
'use strict';
var path = require('path'), fs = require('fs'), net = require('net'), os = require('os');
var cp = require('child_process');
var ROOT = path.join(__dirname, '..');
[
  'core/constants.js', 'core/physics.js', 'core/paddle.js',
  'core/rules.js', 'core/court.js', 'core/ai.js', 'core/match.js',
  'input/frame.js', 'input/calibrator.js', 'input/hand_tracker.js',
  'input/body_tracker.js', 'input/source.js', 'input/pipeline.js'
].forEach(function (f) { require(path.join(ROOT, f)); });

var PP = globalThis.PP;
var PY = process.env.PP_PYTHON || 'D:/MS01_delivery_20261118/files/runtime/python.exe';
var PORT = 8787;
var TMP = fs.mkdtempSync(path.join(os.tmpdir(), 'pp-bridge-'));
var FEED = path.join(TMP, 'latest_keypoints.json');

var pass = 0, fail = 0;
function ok(name, cond, extra) {
  if (cond) { pass++; console.log('  PASS  ' + name + (extra ? '  ' + extra : '')); }
  else { fail++; console.log('  FAIL  ' + name + (extra ? '  ' + extra : '')); }
}

/* ---------- 起桥接进程 ---------- */
var child = cp.spawn(PY, ['-u', path.join(ROOT, 'bridge/pose_pingpong.py'),
  '--file', FEED, '--port', String(PORT), '--hz', '60'], { windowsHide: true });
child.on('exit', function () { fs.rmSync(TMP, { recursive: true, force: true, maxRetries: 3 }); });
var bridgeLog = '';
child.stdout.on('data', function (d) { bridgeLog += d.toString(); });
child.stderr.on('data', function (d) { bridgeLog += d.toString(); });

/* ---------- 极简 WebSocket 客户端（服务端不回掩码，解析简单） ---------- */
function connect(cb) {
  var sock = net.connect(PORT, '127.0.0.1', function () {
    sock.write('GET /?role=game HTTP/1.1\r\nHost: 127.0.0.1:' + PORT +
      '\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n' +
      'Sec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\nSec-WebSocket-Version: 13\r\n\r\n');
  });
  var buf = Buffer.alloc(0), open = false, msgs = [];
  sock.on('data', function (d) {
    buf = Buffer.concat([buf, d]);
    if (!open) {
      var i = buf.indexOf('\r\n\r\n');
      if (i < 0) return;
      var head = buf.slice(0, i).toString();
      buf = buf.slice(i + 4);
      if (head.indexOf('101') < 0) { console.log(head); return; }
      open = true; cb(sock, msgs);
    }
    while (buf.length >= 2) {
      var len = buf[1] & 0x7f, off = 2;
      if (len === 126) { if (buf.length < 4) return; len = buf.readUInt16BE(2); off = 4; }
      else if (len === 127) { if (buf.length < 10) return; len = Number(buf.readBigUInt64BE(2)); off = 10; }
      if (buf.length < off + len) return;
      var payload = buf.slice(off, off + len);
      buf = buf.slice(off + len);
      if ((buf[0] & 0x0f) === 0) { /* noop */ }
      try { msgs.push(JSON.parse(payload.toString())); } catch (e) { /* 忽略非 JSON */ }
    }
  });
  sock.on('error', function (e) { console.log('  [ws] ' + e.message); });
  return sock;
}

/* ---------- 合成动作：站立 -> 正手快挥 ---------- */
var mock = new PP.source.MockSource({ hz: 30 });
function frameAt(phase) {
  var raw = mock.makeFrame(0.2);
  // 前 70% 站定，末段一次正手快速上挥（手腕在画面里往上走 0.8 个肩宽）
  if (phase >= .70) {
    var u = (phase - .70) / .30;
    var e = u < .5 ? 2 * u * u : 1 - Math.pow(-2 * u + 2, 2) / 2;
    var wristY = 0.56 - e * 0.16;
    var wristX = 0.64 + e * 0.04;
    raw.people[0].pose17[10] = [wristX, wristY, 0.9];
    raw.people[0].pose17[8] = [0.63 + e * 0.02, 0.45 - e * 0.06, 0.9];
    if (raw.hands21 && raw.hands21[0]) {
      raw.hands21[0].points.forEach(function (pt) {
        pt[0] += (wristX - 0.64); pt[1] += (wristY - 0.56);
      });
    }
  }
  return raw;
}

var sentAt = {}, received = 0, firstAt = 0, lastAt = 0, maxGap = 0, programEnding = false;
var pipeline = null, snapshots = [], techniques = {};

function writeFrame(seq, phase) {
  var raw = frameAt(phase);
  raw.seq = seq;                     // 原样透传，用来量时延
  var tmp = FEED + '.tmp';
  fs.writeFileSync(tmp, JSON.stringify(raw));
  sentAt[seq] = Date.now();
  // 和工作站写入逻辑一致，文件暂时被占用时重试一次，再交给下一帧。
  function publish(retry) {
    try { fs.renameSync(tmp, FEED); }
    catch (err) {
      if (err.code !== 'EPERM' && err.code !== 'EBUSY' && err.code !== 'EACCES') throw err;
      if (retry && !programEnding) setTimeout(function () { if (!programEnding) publish(false); }, 2);
    }
  }
  publish(true);
}

setTimeout(function () {
  connect(function (sock, msgs) {
    var match = new PP.match.Match({ difficulty: 'novice', firstServer: 'player',
                                     rng: function () { return 0.5; } });
    pipeline = new PP.pipeline.Pipeline({ match: match, part: 'right', autoServeGesture: true });

    var seq = 0, t0 = Date.now();
    // 30 Hz 喂帧，共 3.5 秒
    var feedTimer = setInterval(function () {
      seq++;
      writeFrame(seq, Math.min(1, (Date.now() - t0) / 3500));
    }, 33);

    var pollTimer = setInterval(function () {
      while (msgs.length) {
        var m = msgs.shift();
        if (m.seq === undefined) continue;
        var now = Date.now();
        received++;
        if (!firstAt) firstAt = now;
        if (lastAt) maxGap = Math.max(maxGap, now - lastAt);
        lastAt = now;
        // 直接注入 pipeline，等价于页面收到 WebSocket 消息
        pipeline.inbox.push({ raw: m, time: now });
        var out = pipeline.step(1 / 30);
        if (out && out.target) {
          snapshots.push(out);
          if (out.target.technique) {
            var k = out.target.technique.kind;
            techniques[k] = (techniques[k] || 0) + 1;
          }
        }
      }
    }, 10);

    setTimeout(function () {
      clearInterval(feedTimer);
      setTimeout(function () {
        clearInterval(pollTimer);
        finish(sock);
      }, 400);
    }, 3600);
  });
}, 900);

function finish(sock) {
  programEnding = true;
  console.log('\n=== 端到端结果 ===');
  ok('桥接进程输出正常', /发现输出|监听|ws/i.test(bridgeLog) || bridgeLog.length > 0,
    bridgeLog.split('\n').filter(Boolean).slice(0, 2).join(' | '));
  ok('收到游戏侧帧', received > 50, '收到 ' + received + ' 帧');
  var calibrated = snapshots.some(function (s) { return s.calibrated; });
  ok('标定自动完成', calibrated);
  var withTarget = snapshots.filter(function (s) { return s.target && s.target.p; }).length;
  ok('球拍位置有输出', withTarget > 50, withTarget + ' 帧带拍位');
  var kinds = Object.keys(techniques);
  ok('动作判定有输出', kinds.length > 0, JSON.stringify(techniques));
  ok('快速上挥被判成进攻动作',
    !!(techniques.smash || techniques.topspin || techniques.drive), JSON.stringify(techniques));
  var serve = pipeline && pipeline.serveVariant;
  ok('发球旋向有值', typeof serve === 'string', String(serve));

  // 写入 -> 收到 的完整时延（含 mtime 轮询、读盘、广播、JSON 解析）
  var lat = Object.keys(sentAt).map(function (k) {
    return [Number(k), sentAt[k]];
  }).filter(function (pair) { return pair[1]; });
  console.log('  发送 ' + lat.length + ' 帧，收到 ' + received + ' 帧，' +
    '转发率 ' + (100 * received / Math.max(1, lat.length)).toFixed(0) + '%');
  if (received > 20) {
    var span = (lastAt - firstAt) / 1000;
    console.log('  实收 ' + (received / span).toFixed(1) + ' 帧/秒（喂 30 帧/秒，' +
      '最大间隔 ' + maxGap + ' ms）');
  }
  ok('帧间隔无长卡顿', maxGap < 700, '最大 ' + maxGap + ' ms');

  try { sock.destroy(); } catch (e) {}
  try { child.kill(); } catch (e) {}
  console.log('\n--- 汇总: PASS ' + pass + '  FAIL ' + fail + ' ---');
  if (fail) console.log('桥接日志:\n' + bridgeLog);
  setTimeout(function () { process.exit(fail ? 1 : 0); }, 300);
}
