// 只加载官方GUI的接口模型和输入转换器；不初始化Avalonia、不启动任务。
using System.Collections;
using System.Reflection;
using System.Runtime.Loader;
using System.Text.Json;

var root = Path.GetFullPath(args[0]);
AssemblyLoadContext.Default.Resolving += (_, name) => {
    foreach (var dir in new[] { root, Path.Combine(root, "libs") }) {
        var path = Path.Combine(dir, name.Name + ".dll");
        if (File.Exists(path)) return AssemblyLoadContext.Default.LoadFromAssemblyPath(path);
    }
    return null;
};
var assembly = AssemblyLoadContext.Default.LoadFromAssemblyPath(Path.Combine(root, "libs/MFAAvalonia.Core.dll"));
var jsonAssembly = AssemblyLoadContext.Default.LoadFromAssemblyPath(Path.Combine(root, "libs/Newtonsoft.Json.dll"));
var jsonType = jsonAssembly.GetType("Newtonsoft.Json.JsonConvert", true)!;
var settingsType = jsonAssembly.GetType("Newtonsoft.Json.JsonSerializerSettings", true)!;
var settings = Activator.CreateInstance(settingsType)!;
var converters = (IList)settingsType.GetProperty("Converters")!.GetValue(settings)!;
// 与GUI的PI加载器一致，启用字符串选项引用转换器。
foreach (var converter in new[] { "MaaInterfaceSelectOptionConverter", "MaaInterfaceSelectAdvancedConverter" }) {
    var type = assembly.GetType("MFAAvalonia.Helper.Converters." + converter, true)!;
    converters.Add(Activator.CreateInstance(type, new object[] { false })!);
}
var deserialize = jsonType.GetMethod("DeserializeObject", new[] { typeof(string), typeof(Type), settingsType })!;
var interfaceType = assembly.GetType("MFAAvalonia.Extensions.MaaFW.MaaInterface", true)!;
var model = deserialize.Invoke(null, new object[] { File.ReadAllText(Path.Combine(root, "interface.json")), interfaceType, settings })!;
object? Read(object item, string name) => item.GetType().GetProperty(name)?.GetValue(item)
    ?? item.GetType().GetField(name)?.GetValue(item);
var tasks = ((IEnumerable)Read(model, "Task")!).Cast<object>().ToArray();
var options = (IDictionary)Read(model, "Option")!;
if (tasks.Length != 17 || !tasks.Any(task => Equals(Read(task, "Entry"), "Entry_ContinuousConcert")))
    throw new Exception("Expected 17 tasks including the separate continuous concert entry");
var inputs = new Dictionary<string, JsonElement>();
foreach (DictionaryEntry item in options) {
    var option = item.Value!;
    if (!Equals(Read(option, "Type"), "input")) continue;
    var values = new Dictionary<string, string>();
    foreach (var field in ((IEnumerable)Read(option, "Inputs")!).Cast<object>()) {
        var name = (string)Read(field, "Name")!;
        values[name] = name switch {
            "目标PT" => "2009788",
            "队名" => "刷粉",
            _ when name.Contains("关卡") => "05",
            _ when name.Contains("海选") => "3",
            _ => "7",
        };
    }
    var processed = (string)option.GetType().GetMethod("GenerateProcessedPipeline")!.Invoke(option, new object[] { values })!;
    inputs[(string)item.Key] = JsonDocument.Parse(processed).RootElement.Clone();
}
if (inputs.Count != 6) throw new Exception("Expected 6 input options");
var recruit = inputs["海选招募轮数"].GetProperty("AutoRecruit_RoundsConfig").GetProperty("attach").GetProperty("value");
var count = inputs["手动输入巡演执行次数"].GetProperty("巡演_custom启动_输入").GetProperty("custom_action_param").GetProperty("tour_count");
var day = inputs["手动输入巡演关卡"].GetProperty("Flag_目标关卡_next").GetProperty("template");
if (recruit.GetInt32() != 3 || count.GetInt32() != 7 || day.GetString() != "TourConcert/巡演05.png")
    throw new Exception("Input conversion mismatch");
var auto = options["游戏内自动打歌"]!;
if (!Equals(Read(auto, "Type"), "switch") || !Equals(Read(auto, "DefaultCase"), "No"))
    throw new Exception("Expected a real game auto switch");
var download = options["自动下载演唱会资源"]!;
if (!Equals(Read(download, "Type"), "switch") || !Equals(Read(download, "DefaultCase"), "No"))
    throw new Exception("Expected automatic resource download to be a disabled-by-default switch");
var repeats = inputs["连续打歌场数"].GetProperty("ContinuousConcert_RoundsConfig").GetProperty("attach").GetProperty("value");
var team = inputs["连续打歌队名"].GetProperty("ContinuousConcert_TeamNameConfig").GetProperty("attach").GetProperty("value");
if (repeats.GetInt32() != 7 || team.GetString() != "刷粉")
    throw new Exception("Continuous live inputs mismatch");
var ptGoal = inputs["连续演唱会活动目标PT"].GetProperty("ContinuousConcert_EventPtGoal").GetProperty("attach").GetProperty("value");
if (ptGoal.GetString() != "2009788") throw new Exception("Event PT goal input mismatch");
Console.WriteLine(JsonSerializer.Serialize(new { task_count = tasks.Length, option_count = options.Count,
    input_options = inputs, avalonia_initialized = false, live_game_connected = false }));
