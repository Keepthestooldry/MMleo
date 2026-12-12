// Local adaptation for MFAAvalonia v2.16.4; distributed with its GPL-3.0 source patch.
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Linq;
using System.Net;
using System.Net.Sockets;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text;
using MaaFramework.Binding;
using Newtonsoft.Json;
using Newtonsoft.Json.Linq;

namespace MFAAvalonia.Helper;

public static class MmleoLdPlayerDevices
{
    public record Endpoint(string Host, int Port);
    public interface IProbe
    {
        IEnumerable<Endpoint> Listeners(int pid);
        string? DirectBoot(Endpoint endpoint);
        bool Connect(string adbPath, string address);
        string? AdbBoot(string adbPath, string address);
    }

    public static bool IsVerified(string config)
    {
        try { return JObject.Parse(config)["mmleo_ldplayer"]?["verified"]?.Value<bool>() == true; }
        catch { return false; }
    }

    public static AdbDeviceInfo? FindMatch(AdbDeviceInfo current, IEnumerable<AdbDeviceInfo> devices,
                                          IProbe? probe = null)
    {
        var verified = devices.Where(x => IsVerified(x.Config)).ToArray();
        try
        {
            var saved = JObject.Parse(current.Config)["extras"]?["ld"];
            if (saved != null)
            {
                var match = verified.FirstOrDefault(x => {
                    var ld = JObject.Parse(x.Config)["extras"]?["ld"];
                    return (int?)ld?["index"] == (int?)saved["index"]
                        && string.Equals((string?)ld?["path"], (string?)saved["path"], StringComparison.OrdinalIgnoreCase);
                });
                if (match != null) return match;
            }
            var exact = verified.FirstOrDefault(x => x.AdbSerial == current.AdbSerial);
            if (exact != null) return exact;
            if (verified.Length == 0) return null;
            probe ??= new WindowsProbe();
            var boot = probe.AdbBoot(current.AdbPath, current.AdbSerial);
            if (boot == null) return null;
            var hash = Convert.ToHexString(SHA256.HashData(Encoding.UTF8.GetBytes(boot)));
            return verified.FirstOrDefault(x => (string?)JObject.Parse(x.Config)["mmleo_ldplayer"]?["boot_hash"] == hash);
        }
        catch { return null; }
    }

    public static int SelectIndex(IList<AdbDeviceInfo> devices, AdbDeviceInfo? saved, int launchIndex = -1)
    {
        if (launchIndex >= 0)
        {
            for (var i = 0; i < devices.Count; i++)
                if (IsVerified(devices[i].Config)
                    && (int?)JObject.Parse(devices[i].Config)["extras"]?["ld"]?["index"] == launchIndex) return i;
            return -1;
        }
        var match = saved == null ? null : FindMatch(saved, devices);
        if (match != null) return devices.IndexOf(match);
        if (saved != null)
        {
            bool savedLd;
            try { savedLd = JObject.Parse(saved.Config)["extras"]?["ld"] != null; }
            catch { savedLd = false; }
            if (!savedLd)
                for (var i = 0; i < devices.Count; i++)
                    if (devices[i].AdbSerial == saved.AdbSerial && devices[i].AdbPath == saved.AdbPath)
                        return i;
        }
        for (var i = 0; i < devices.Count; i++) if (IsVerified(devices[i].Config)) return i;
        return -1;
    }

    public static AdbDeviceInfo[] Normalize(IEnumerable<AdbDeviceInfo> source, IProbe? probe = null,
                                           Action<string>? warning = null)
    {
        var devices = source.ToArray();
        if (probe == null && !OperatingSystem.IsWindows()) return devices;
        probe ??= new WindowsProbe();
        var verified = new Dictionary<int, (string Boot, AdbDeviceInfo Device)>();
        var originalLd = new HashSet<AdbDeviceInfo>();
        var boots = new Dictionary<(string, string), string?>();
        string? Boot(AdbDeviceInfo d)
        {
            var key = (d.AdbPath, d.AdbSerial);
            if (!boots.TryGetValue(key, out var value))
                boots[key] = value = probe.AdbBoot(d.AdbPath, d.AdbSerial);
            return value;
        }
        foreach (var device in devices)
        {
            JObject config;
            try { config = JObject.Parse(device.Config); } catch { continue; }
            var ld = config["extras"]?["ld"];
            if (ld?["enable"]?.Value<bool>() != true) continue;
            originalLd.Add(device);
            var pid = ld["pid"]?.Value<int>() ?? 0;
            if (pid <= 0) continue;
            if (verified.ContainsKey(pid)) continue;
            var index = ld["index"]?.Value<int>() ?? 0;
            // Probe only listeners owned by this VM. A different emulator's loopback
            // listener must never determine the LDPlayer address.
            foreach (var endpoint in probe.Listeners(pid).OrderBy(x => Math.Abs(x.Port - (5555 + index * 2))).Take(8))
            {
                var directBoot = probe.DirectBoot(endpoint);
                if (string.IsNullOrEmpty(directBoot)) continue;
                var address = $"{endpoint.Host}:{endpoint.Port}";
                if (!probe.Connect(device.AdbPath, address)) continue;
                if (probe.AdbBoot(device.AdbPath, address) != directBoot) continue;
                config["mmleo_ldplayer"] = new JObject {
                    ["verified"] = true, ["address"] = address,
                    ["boot_hash"] = Convert.ToHexString(SHA256.HashData(Encoding.UTF8.GetBytes(directBoot)))
                };
                var normalized = new AdbDeviceInfo(device.Name, device.AdbPath, address,
                    (AdbScreencapMethods)64, device.InputMethods, config.ToString(Formatting.None));
                verified[pid] = (directBoot, normalized);
                break;
            }
            if (!verified.ContainsKey(pid))
                warning?.Invoke($"无法核对雷电实例{index}的实际ADB设备，已略过该未验证入口。");
        }
        var result = new List<AdbDeviceInfo>();
        var emitted = new HashSet<string>();
        foreach (var device in devices)
        {
            if (originalLd.Contains(device))
            {
                var pid = JObject.Parse(device.Config)["extras"]?["ld"]?["pid"]?.Value<int>() ?? 0;
                if (verified.TryGetValue(pid, out var item) && emitted.Add(item.Boot)) result.Add(item.Device);
                continue;
            }
            if (verified.Count > 0)
            {
                var boot = Boot(device);
                if (boot != null && verified.Values.Any(x => x.Boot == boot)) continue;
            }
            result.Add(device);
        }
        return result.ToArray();
    }

    public sealed class WindowsProbe : IProbe
    {
        [StructLayout(LayoutKind.Sequential)]
        private struct TcpRow { public uint State, LocalAddress, LocalPort, RemoteAddress, RemotePort, Pid; }
        [DllImport("iphlpapi.dll")]
        private static extern uint GetExtendedTcpTable(IntPtr table, ref int size, bool order,
                                                       int family, int tableClass, uint reserved);
        public IEnumerable<Endpoint> Listeners(int pid)
        {
            var result = new List<Endpoint>();
            var size = 0;
            GetExtendedTcpTable(IntPtr.Zero, ref size, false, 2, 3, 0);
            if (size <= 0) return result;
            var memory = Marshal.AllocHGlobal(size);
            try
            {
                if (GetExtendedTcpTable(memory, ref size, false, 2, 3, 0) != 0) return result;
                var count = Marshal.ReadInt32(memory);
                var stride = Marshal.SizeOf<TcpRow>();
                for (var i = 0; i < count; i++)
                {
                    var row = Marshal.PtrToStructure<TcpRow>(memory + 4 + i * stride);
                    if (row.Pid != pid || row.State != 2) continue;
                    var port = (int)(((row.LocalPort & 255) << 8) | ((row.LocalPort >> 8) & 255));
                    var ip = new IPAddress(row.LocalAddress);
                    if (port < 1024 || !(ip.Equals(IPAddress.Any) || IPAddress.IsLoopback(ip))) continue;
                    // 127.0.0.2 reaches the VM wildcard listener even if another
                    // emulator owns a more specific 127.0.0.1 listener on this port.
                    result.Add(new Endpoint(ip.Equals(IPAddress.Any) ? "127.0.0.2" : ip.ToString(), port));
                }
            }
            finally { Marshal.FreeHGlobal(memory); }
            return result.Distinct();
        }

        private static string? Run(string path, params string[] args)
        {
            try
            {
                var start = new ProcessStartInfo(path) { UseShellExecute = false, CreateNoWindow = true,
                    RedirectStandardOutput = true, RedirectStandardError = true };
                foreach (var arg in args) start.ArgumentList.Add(arg);
                using var process = Process.Start(start);
                if (process == null) return null;
                var stdout = process.StandardOutput.ReadToEndAsync();
                var stderr = process.StandardError.ReadToEndAsync();
                if (!process.WaitForExit(1500)) { process.Kill(); return null; }
                return process.ExitCode == 0 ? stdout.GetAwaiter().GetResult() : null;
            }
            catch { return null; }
        }
        private static string? ParseBoot(string? value) =>
            Guid.TryParse(value?.Trim(), out var boot) ? boot.ToString("D") : null;
        public bool Connect(string path, string address) =>
            Run(path, "connect", address) is { } output
            && output.Contains("connected", StringComparison.OrdinalIgnoreCase)
            && !output.Contains("cannot", StringComparison.OrdinalIgnoreCase);
        public string? AdbBoot(string path, string address) =>
            ParseBoot(Run(path, "-s", address, "shell", "cat", "/proc/sys/kernel/random/boot_id"));

        private static byte[] Read(NetworkStream stream, int count)
        {
            var result = new byte[count];
            stream.ReadExactly(result);
            return result;
        }
        private static void Send(NetworkStream stream, uint command, uint arg0, uint arg1, byte[] data)
        {
            foreach (var field in new[] { command, arg0, arg1, (uint)data.Length,
                                         (uint)data.Sum(x => (int)x), command ^ uint.MaxValue })
                stream.Write(BitConverter.GetBytes(field));
            stream.Write(data);
        }
        public string? DirectBoot(Endpoint endpoint)
        {
            try
            {
                using var client = new TcpClient(AddressFamily.InterNetwork);
                if (!client.ConnectAsync(endpoint.Host, endpoint.Port).Wait(300)) return null;
                using var stream = client.GetStream();
                stream.ReadTimeout = stream.WriteTimeout = 400;
                Send(stream, 0x4e584e43, 0x01000000, 4096, Encoding.ASCII.GetBytes("host::\0"));
                var header = Read(stream, 24);
                var length = BitConverter.ToInt32(header, 12);
                if (BitConverter.ToUInt32(header, 0) != 0x4e584e43 || length < 0 || length > 65536) return null;
                Read(stream, length);
                Send(stream, 0x4e45504f, 1, 0, Encoding.ASCII.GetBytes("shell:cat /proc/sys/kernel/random/boot_id\0"));
                var output = new List<byte>();
                for (var i = 0; i < 16; i++)
                {
                    header = Read(stream, 24);
                    var command = BitConverter.ToUInt32(header, 0);
                    var remoteId = BitConverter.ToUInt32(header, 4);
                    length = BitConverter.ToInt32(header, 12);
                    if (length < 0 || length > 4096) return null;
                    var data = Read(stream, length);
                    if (command == 0x45545257)
                    {
                        output.AddRange(data);
                        Send(stream, 0x59414b4f, 1, remoteId, Array.Empty<byte>());
                    }
                    if (command == 0x45534c43)
                    {
                        Send(stream, command, 1, remoteId, Array.Empty<byte>());
                        return ParseBoot(Encoding.UTF8.GetString(output.ToArray()));
                    }
                }
            }
            catch { }
            return null;
        }
    }
}
