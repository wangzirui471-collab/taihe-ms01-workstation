using System;
using System.Collections.Generic;
using System.Net;
using System.Net.Sockets;
using System.Text;

// OSC / 简化 UDP 输出：把关键点发给 TouchDesigner / Max/MSP / VSeeFace 之类的外部软件。
// 只做"发出去"这一件事，不做接收、不做同步、不做压缩 —— 演示时接大屏/互动装置够用。
// 消息格式（OSC 1.0 二进制，地址模式）：
//   /ms01/person/<id>/joint/<n>   <x> <y> <z> <conf>   四个 float32
//   /ms01/person/<id>/action      <label: string>      动作名
//   /ms01/frame                   <seq: int32>         帧号（方便外部对齐）
public static class StationOsc {

    public static bool Enabled;
    public static string Host = "127.0.0.1";
    public static int Port = 9000;

    static UdpClient _client;
    static IPEndPoint _end;

    static void Ensure() {
        if (_client != null) return;
        try {
            _client = new UdpClient();
            _end = new IPEndPoint(IPAddress.Parse(Host), Port);
        } catch (Exception) { _client = null; }
    }

    public static void Close() {
        try { if (_client != null) _client.Close(); } catch (Exception) { }
        _client = null;
    }

    public static void SendFrame(Dictionary<string, object> keypoints) {
        if (!Enabled || keypoints == null) return;
        Ensure();
        if (_client == null) return;
        try {
            object seq;
            if (keypoints.TryGetValue("sequence", out seq))
                Send("/ms01/frame", new object[] { Convert.ToInt32(seq) });
            object people;
            if (!keypoints.TryGetValue("people", out people) || !(people is System.Collections.IEnumerable) || people is string) return;
            foreach (var item in (System.Collections.IEnumerable)people) {
                var person = item as Dictionary<string, object>;
                if (person == null) continue;
                object idValue;
                int pid = person.TryGetValue("id", out idValue) ? Convert.ToInt32(idValue) : 0;
                object poseValue;
                if (person.TryGetValue("pose33", out poseValue) && poseValue is System.Collections.IEnumerable && !(poseValue is string)) {
                    int index = 0;
                    foreach (var raw in (System.Collections.IEnumerable)poseValue) {
                        var row = raw as System.Collections.IEnumerable;
                        if (row != null && !(row is string)) {
                            var list = new List<double>();
                            foreach (var q in row) list.Add(Convert.ToDouble(q));
                            if (list.Count >= 3) {
                                float conf = list.Count >= 4 ? (float)list[3] : 1f;
                                Send("/ms01/person/" + pid + "/joint/" + index,
                                     new object[] { (float)list[0], (float)list[1], (float)list[2], conf });
                            }
                        }
                        index++;
                        if (index >= 33) break;
                    }
                }
            }
            object actions;
            if (keypoints.TryGetValue("actions", out actions) && actions is System.Collections.IEnumerable && !(actions is string)) {
                foreach (System.Collections.DictionaryEntry entry in (actions as System.Collections.IDictionary) ?? new System.Collections.Hashtable()) { }
            }
        } catch (Exception) { }
    }

    // ---- OSC 1.0 二进制编码 ----
    static void Send(string address, object[] args) {
        if (_client == null) return;
        byte[] payload = Encode(address, args);
        try { _client.Send(payload, payload.Length, _end); } catch (Exception) { }
    }

    static byte[] Encode(string address, object[] args) {
        var buffer = new List<byte>();
        AddString(buffer, address);
        var tags = new StringBuilder(",");
        foreach (var arg in args) {
            if (arg is float) tags.Append('f');
            else if (arg is int) tags.Append('i');
            else if (arg is string) tags.Append('s');
            else tags.Append('f');
        }
        AddString(buffer, tags.ToString());
        foreach (var arg in args) {
            if (arg is string) AddString(buffer, (string)arg);
            else if (arg is int) AddInt(buffer, (int)arg);
            else AddFloat(buffer, Convert.ToSingle(arg));
        }
        return buffer.ToArray();
    }

    static void AddString(List<byte> buffer, string value) {
        byte[] raw = Encoding.ASCII.GetBytes(value);
        buffer.AddRange(raw);
        buffer.Add(0);
        while (buffer.Count % 4 != 0) buffer.Add(0);
    }

    static void AddInt(List<byte> buffer, int value) {
        byte[] raw = BitConverter.GetBytes(IPAddress.HostToNetworkOrder(value));
        buffer.AddRange(raw);
    }

    static void AddFloat(List<byte> buffer, float value) {
        byte[] raw = BitConverter.GetBytes(value);
        if (BitConverter.IsLittleEndian) Array.Reverse(raw);
        buffer.AddRange(raw);
    }
}
