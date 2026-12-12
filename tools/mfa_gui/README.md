# MFA雷电设备识别适配

基于官方MFAAvalonia v2.16.4，提交`edfb87ac7a049a50b7921658cc206265c8b9e4e5`。本目录的MFA源码适配遵守其GPL-3.0许可，LICENSE与包内source-patches保留原许可和可重建补丁；不改变MMleo自身其他文件的许可。

启动、手动刷新、恢复设备均使用同一归一化逻辑：先读取雷电实例的PID和索引，只探测该进程实际监听的本机端口；通过只读ADB协议及ADB服务分别核对设备启动标识，确认一致后才建立规范连接。相同实例的原生项和网络别名合并，其他实际设备保留。当前选择、手工连接及多开索引按确认后的实例恢复。无法核对的雷电项不自动回退到共享编号。显示层只隐藏已验证设备的技术地址，编辑详情仍可查看地址。

`MmleoNormalizeLdPlayer`是实例级开关，完整验证包启动器默认启用；Windows以外保持官方设备发现行为。快速截图使用检测结果中的最新PID/地址，兼容旧独立配置并继续核对实际UUID。

## 本机工具与构建

- SDK：`D:\Dependencies\dotnet\runtime\10.0.404\dotnet.exe`，通过微软官方release-metadata校验SHA512；压缩包在`D:\Dependencies\dotnet\downloads`。
- NuGet包/HTTP缓存：`D:\Dependencies\dotnet\nuget`；CLI配置：`D:\Dependencies\dotnet\cli-home`。未改系统PATH、现有.NET或全局NuGet设置。
- 官方源码压缩包：`D:\插件\MFAAvalonia\MFAAvalonia-v2.16.4-source.zip`；源码构建副本：`debug/mfa_gui_source/v2.16.4`，保留原有MFA源码目录。
- 固定源码及SDK校验值见versions.json；锁定依赖见locks。

在MMleo-dev执行（同步前退出验证程序）：

```powershell
.\tools\mfa_gui\build_patched_mfa.ps1
.\upgrade-build\python\python.exe -B tools/mfa_gui/package_patch.py
```

完整包构建器会要求并自动应用已编译的MFA补丁，避免重建时恢复成未适配的官方库。只替换验证包的libs/MFAAvalonia.Core.dll，保留其他原生框架和依赖版本。原始库与配置备份记录见debug/mfa_gui_validation/installed.json。

## 验证边界

probe项目直接加载编译后的核心库进行身份、归并、多开、选择及真实显示转换测试；不初始化Avalonia。verify_live.py使用自动发现与已保存连接做只读本机验证；只查询设备标识及连接地址，不发送点击。完整包和输入模型仍由现有验证工具检查，真实窗口和游戏效果由用户自行测试。
