using System.Globalization;
using System.Reflection;
using System.Runtime.Loader;
using MaaFramework.Binding;
using MFAAvalonia.Helper;
using Newtonsoft.Json;
using Newtonsoft.Json.Linq;

var package = Path.GetFullPath(args[0]);
AssemblyLoadContext.Default.Resolving += (_, name) => {
    var file = Path.Combine(package, "libs", name.Name + ".dll");
    return File.Exists(file) ? AssemblyLoadContext.Default.LoadFromAssemblyPath(file) : null;
};
var tests = 0;
void Check(bool condition, string message) { if (!condition) throw new Exception(message); }
AdbDeviceInfo Ld(int index = 0, int pid = 100) => new("雷电模拟器-LDPlayer", "fake-adb", $"emulator-{5554 + index * 2}",
    (AdbScreencapMethods)64, (AdbInputMethods)2,
    new JObject { ["extras"] = new JObject { ["ld"] = new JObject {
        ["enable"] = true, ["index"] = index, ["pid"] = pid, ["path"] = "test-ld" } } }.ToString());
AdbDeviceInfo Other(string name, string address) => new(name, "fake-adb", address,
    (AdbScreencapMethods)4, (AdbInputMethods)2, "{}");
var converterType = typeof(MmleoLdPlayerDevices).Assembly.GetType("MFAAvalonia.Helper.Converters.DeviceDisplayConverter", true)!;
string Display(AdbDeviceInfo device) => (string)converterType.GetMethod("Convert")!.Invoke(
    Activator.CreateInstance(converterType), new object?[] { device, typeof(string), null, CultureInfo.InvariantCulture })!;

if (args.Length > 1 && args[1] == "--live")
{
    var source = JArray.Parse(File.ReadAllText(args[2])).Select(token => new AdbDeviceInfo(
        (string)token["name"]!, (string)token["adb_path"]!, (string)token["address"]!,
        unchecked((AdbScreencapMethods)(ulong)token["screencap_methods"]!),
        unchecked((AdbInputMethods)(ulong)token["input_methods"]!), token["config"]!.ToString(Formatting.None))).ToArray();
    var warnings = new List<string>();
    var result = MmleoLdPlayerDevices.Normalize(source, warning: warnings.Add);
    var ld = result.Where(x => MmleoLdPlayerDevices.IsVerified(x.Config)).ToArray();
    Check(ld.Length > 0, "No verified LDPlayer detected: " + string.Join(";", warnings));
    Check(ld.Select(x => x.AdbSerial).Distinct().Count() == ld.Length, "Duplicate LDPlayer addresses");
    var report = new { input_count = source.Length, output_count = result.Length,
        devices = result.Select(x => new { display = Display(x), address = x.AdbSerial,
            config = JObject.Parse(x.Config), verified_ld = MmleoLdPlayerDevices.IsVerified(x.Config) }),
        warnings, inputs_sent = 0, gui_opened = false };
    File.WriteAllText(args[3], JsonConvert.SerializeObject(report, Formatting.Indented));
    Console.WriteLine(JsonConvert.SerializeObject(report, Formatting.Indented));
    return;
}

{
    var p = new FakeProbe();
    var result = MmleoLdPlayerDevices.Normalize(new[] { Ld(), Other("network", "127.0.0.2:5555") }, p);
    Check(result.Length == 1 && MmleoLdPlayerDevices.IsVerified(result[0].Config), "Alias was not merged");
    Check(result[0].AdbSerial == "127.0.0.2:5555", "Unsafe shared serial retained");
    Check(Display(result[0]) == "雷电模拟器 [0]", "Technical address leaked into display"); tests++;
}
{
    var p = new FakeProbe(); p.Boots["emulator-5554"] = "mumu"; p.Boots["127.0.0.1:16384"] = "mumu";
    var result = MmleoLdPlayerDevices.Normalize(new[] { Other("MuMu", "127.0.0.1:16384"), Ld(),
        Other("network", "127.0.0.2:5555") }, p);
    Check(result.Length == 2 && result.Any(x => x.Name == "MuMu"), "Different emulator was merged");
    Check(result.Single(x => MmleoLdPlayerDevices.IsVerified(x.Config)).AdbSerial == "127.0.0.2:5555", "Wrong emulator selected"); tests++;
}
{
    var p = new FakeProbe(); p.Ports[101] = 5557; p.Direct[5557] = "ld1"; p.Boots["127.0.0.2:5557"] = "ld1";
    var result = MmleoLdPlayerDevices.Normalize(new[] { Ld(), Ld(1,101), Other("same-name", "127.0.0.2:5555"),
        Other("same-name", "127.0.0.2:5557") }, p);
    Check(result.Length == 2, "Separate LD instances merged");
    Check(MmleoLdPlayerDevices.SelectIndex(result,null,1) == 1, "Launch instance not respected");
    Check(MmleoLdPlayerDevices.SelectIndex(result,null,9) == -1, "Missing launch instance fell back to another device"); tests++;
}
{
    var p = new FakeProbe(); p.Direct.Clear();
    var warnings = new List<string>();
    var result = MmleoLdPlayerDevices.Normalize(new[] { Ld() }, p, warnings.Add);
    Check(result.Length == 0 && warnings.Count == 1, "Unverified native entry remained selectable"); tests++;
}
{
    var p = new FakeProbe(); p.Boots["127.0.0.2:5555"] = "wrong";
    Check(MmleoLdPlayerDevices.Normalize(new[] { Ld() },p).Length == 0, "ADB/direct identity mismatch accepted"); tests++;
}
{
    var p = new FakeProbe { CanConnect = false };
    Check(MmleoLdPlayerDevices.Normalize(new[] { Ld() },p).Length == 0, "Failed connect accepted"); tests++;
}
{
    var p = new FakeProbe(); var original = Other("MuMu","127.0.0.1:16384");
    var result = MmleoLdPlayerDevices.Normalize(new[] { original },p);
    Check(result.Length == 1 && ReferenceEquals(result[0],original) && p.Connections == 0, "Unrelated device modified"); tests++;
}
{
    var p = new FakeProbe(); var result = MmleoLdPlayerDevices.Normalize(new[] { Ld(),Ld() },p);
    Check(result.Length == 1 && p.Connections == 1, "Duplicate native records not merged"); tests++;
}
{
    var p = new FakeProbe(); var result = MmleoLdPlayerDevices.Normalize(new[] { Ld() },p);
    Check(MmleoLdPlayerDevices.FindMatch(Other("manual","127.0.0.2:5555"),result,p) != null, "Custom alias not matched");
    Check(MmleoLdPlayerDevices.FindMatch(Ld(),result,p) != null, "Saved LD instance not recovered");
    Check(MmleoLdPlayerDevices.SelectIndex(result,Ld()) == 0, "Saved LD not selected"); tests++;
}
Check(!MmleoLdPlayerDevices.IsVerified("{}") && !MmleoLdPlayerDevices.IsVerified("{broken"), "Malformed marker accepted"); tests++;
{
    var p = new FakeProbe(); var other = Other("MuMu", "127.0.0.1:16384");
    p.Boots[other.AdbSerial] = "mumu";
    var result = MmleoLdPlayerDevices.Normalize(new[] { other, Ld() }, p);
    Check(MmleoLdPlayerDevices.SelectIndex(result,other) == 0, "Explicit different-emulator choice was overwritten"); tests++;
}
var configKeys = typeof(MmleoLdPlayerDevices).Assembly.GetType("MFAAvalonia.Configuration.ConfigurationKeys", true)!;
Check((bool)configKeys.GetMethod("IsInstanceScoped")!.Invoke(null,new object[]{"MmleoNormalizeLdPlayer"})!, "Normalization option is not instance scoped"); tests++;
Console.WriteLine(JsonConvert.SerializeObject(new { tests, passed = true, gui_opened = false, inputs_sent = 0 }));

sealed class FakeProbe : MmleoLdPlayerDevices.IProbe
{
    public Dictionary<int,int> Ports = new() { [100] = 5555 };
    public Dictionary<int,string> Direct = new() { [5555] = "ld0" };
    public Dictionary<string,string> Boots = new() { ["emulator-5554"] = "ld0", ["127.0.0.2:5555"] = "ld0" };
    public bool CanConnect = true;
    public int Connections;
    public IEnumerable<MmleoLdPlayerDevices.Endpoint> Listeners(int pid) => Ports.TryGetValue(pid,out var p)
        ? new[] { new MmleoLdPlayerDevices.Endpoint("127.0.0.2",p) } : Array.Empty<MmleoLdPlayerDevices.Endpoint>();
    public string? DirectBoot(MmleoLdPlayerDevices.Endpoint e) => Direct.GetValueOrDefault(e.Port);
    public bool Connect(string path,string address) { Connections++; return CanConnect; }
    public string? AdbBoot(string path,string address) => Boots.GetValueOrDefault(address);
}
