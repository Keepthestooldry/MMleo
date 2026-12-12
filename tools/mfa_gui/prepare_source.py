"""Apply the small, reproducible device-list patch to the pinned official GPL source."""

from pathlib import Path
import shutil

ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / "debug/mfa_gui_source/v2.16.4/MFAAvalonia"


def main():
    shutil.copy2(Path(__file__).with_name("MmleoLdPlayerDevices.cs"), SOURCE / "Helper/MmleoLdPlayerDevices.cs")
    path = SOURCE / "ViewModels/Pages/TaskQueueViewModel.cs"
    text = path.read_text(encoding="utf-8-sig")
    if "private AdbDeviceInfo[] FindAdbDevices()" not in text:
        assert text.count("MaaProcessor.Toolkit.AdbDevice.Find()") == 3
        text = text.replace("MaaProcessor.Toolkit.AdbDevice.Find()", "FindAdbDevices()")
        anchor = "    private (ObservableCollection<object> devices, int index) DetectAdbDevices(bool strictLaunchTarget = false)"
        assert text.count(anchor) == 1
        text = text.replace(anchor, '''    private bool MmleoNormalizeLdPlayer =>
        OperatingSystem.IsWindows() && Processor.InstanceConfiguration.GetValue("MmleoNormalizeLdPlayer", false);

    private AdbDeviceInfo[] FindAdbDevices()
    {
        var devices = MaaProcessor.Toolkit.AdbDevice.Find();
        return MmleoNormalizeLdPlayer
            ? MmleoLdPlayerDevices.Normalize(devices, warning: message => LoggerHelper.Warn(message))
            : devices.ToArray();
    }

''' + anchor)
        anchor = '''    private int CalculateAdbDeviceIndex(IList<AdbDeviceInfo> devices, bool strictLaunchTarget = false)
    {'''
        assert text.count(anchor) == 1
        text = text.replace(anchor, anchor + '''
        if (MmleoNormalizeLdPlayer)
        {
            AdbDeviceInfo? saved = CurrentDevice as AdbDeviceInfo;
            if (saved == null)
                Processor.InstanceConfiguration.TryGetValue(ConfigurationKeys.AdbDevice, out saved,
                    new UniversalEnumConverter<AdbInputMethods>(), new UniversalEnumConverter<AdbScreencapMethods>());
            return MmleoLdPlayerDevices.SelectIndex(devices, saved, GetPreferredEmulatorIndexFromLaunchConfig());
        }
''')
        anchor = '''        var (selectionVersion, customTarget) = GetAdbSelectionSnapshot();
        if (CurrentController == MaaControllerTypes.PlayCover)'''
        assert text.count(anchor) == 1
        text = text.replace(anchor, '''        var (selectionVersion, customTarget) = GetAdbSelectionSnapshot();
        if (MmleoNormalizeLdPlayer && CurrentController == MaaControllerTypes.Adb)
        {
            if (inTask)
                TaskManager.RunTask(() => AutoDetectDevice(showToast: showToast,
                    strictLaunchTarget: strictLaunchTarget, expectedAdbSelectionVersion: selectionVersion), name: "刷新设备");
            else
                AutoDetectDevice(showToast: showToast, strictLaunchTarget: strictLaunchTarget,
                    expectedAdbSelectionVersion: selectionVersion);
            return;
        }
        if (CurrentController == MaaControllerTypes.PlayCover)''')
        anchor = '''        // 使用同步方式更新设备列表，确保在 AutoDetectDevice 返回前设备已更新'''
        # The normalization must happen inside the dispatcher, after its version guard.
        anchor = '''            if (!IsCurrentAdbSelectionVersion(selectionVersion))
                return false;
'''
        method = text.index("    private bool UpdateDeviceList(")
        location = text.index(anchor, method) + len(anchor)
        text = text[:location] + '''            if (MmleoNormalizeLdPlayer && _customAdbTarget != null)
            {
                var canonical = MmleoLdPlayerDevices.FindMatch(_customAdbTarget, devices.OfType<AdbDeviceInfo>());
                if (canonical != null) _customAdbTarget = canonical;
            }
''' + text[location:]
        path.write_text(text, encoding="utf-8")
    path = SOURCE / "Helper/Converters/DeviceDisplayConverter.cs"
    text = path.read_text(encoding="utf-8-sig")
    anchor = '            return index == -1 ? $"{name} ({device.AdbSerial})" : $"{name} ({device.AdbSerial}) [{index}]";'
    if 'MmleoLdPlayerDevices.IsVerified(device.Config)' not in text:
        assert text.count(anchor) == 1
        text = text.replace(anchor, '''            if (MmleoLdPlayerDevices.IsVerified(device.Config))
                return index == -1 ? name : $"{name} [{index}]";
''' + anchor)
        path.write_text(text, encoding="utf-8")
    path = SOURCE / "Configuration/ConfigurationKeys.cs"
    text = path.read_text(encoding="utf-8-sig")
    if 'public const string MmleoNormalizeLdPlayer' not in text:
        anchor = '    public static readonly HashSet<string> InstanceScopedKeys = new()\n    {'
        assert text.count(anchor) == 1
        text = text.replace(anchor, '    public const string MmleoNormalizeLdPlayer = "MmleoNormalizeLdPlayer";\n\n' + anchor + '\n        MmleoNormalizeLdPlayer,')
        path.write_text(text, encoding="utf-8")
    print("Applied LDPlayer discovery, selection, restore and display patch to official v2.16.4.")


if __name__ == "__main__":
    main()
