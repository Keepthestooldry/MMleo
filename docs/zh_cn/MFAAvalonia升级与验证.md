# MFAAvalonia完整验证包

本次升级使用MFAAvalonia **v2.16.4**，其官方包原生框架实际为 **v5.14.3**。发布工作流、Python SDK及本地验证包统一使用5.14.3；GUI的托管绑定包版本5.10.0不是原生框架版本。

官方版本与接入说明：

- https://github.com/MaaXYZ/MFAAvalonia/releases/tag/v2.16.4
- https://github.com/MaaXYZ/MFAAvalonia/blob/v2.16.4/README.md

## 打开与测试

本机完整验证包：`D:\插件\ES黑科技\MMleo-dev\upgrade-build`。

1. 双击包内的“启动完整验证版.cmd”。
2. 选择安卓设备及官服/B服。包内保留全部16项任务，默认不勾选、不自动运行。
3. 勾选需要测试的任务，再手动开始。海选建议先用指定1轮。
4. 巡演选择“自定义执行次数”或“手动指定关卡”后，才显示对应输入框；关卡填写01至30的两位数字。

验证包自带Python3.12.10和运行依赖，不依赖项目旧`.venv`。MFA仍需要系统.NET10，本机已核对安装10.0.11。原发布包及`test-build`海选包保留，各自配置、日志互相独立。

此包关闭自动开始、版本检查及自动更新。启动器会迁移复制到本包配置中的旧巡演高级输入，保留已有新输入、设备设置、任务勾选和其他选项；不自动读取或覆盖原发布包配置。建议先在新包中选择设备和设置任务。

## 适配内容

- `assets/interface.json`迁移到完整PI V2输入，删除旧`advanced`定义，保留原任务入口和选项case名称，用label更新显示文本。
- `.github/workflows/install.yml`固定GUI与原生框架版本并使用官方仓库；`requirements.txt`固定Python SDK版本。
- 原生库按`runtimes/<平台架构>/native`放置，设备端辅助程序位于`libs/MaaAgentBinary`；图标位于`Assets/logo.ico`。
- 已验证的海选余额、30秒超时和TOUCH/SKIP有限重试行为保留。
- 默认打歌坐标属于正式资源`resource/base/data/music/default_easy.json`，新环境首次打歌时生成`local/temp/Easy.json`；已有校准优先。默认仅适用于1280×720布局，点位不准时执行“检测打歌点位”；损坏或越界坐标会明确停止。

## 重建和离线验证

在`MMleo-dev`执行，重建前关闭完整验证版：

```powershell
.\.venv\Scripts\python.exe -B tools/build_mfa_verification.py
.\upgrade-build\python\python.exe -B tools/verify_mfa_upgrade.py
.\upgrade-build\python\python.exe -B tools/verify_music_player.py --agent-package upgrade-build
.\upgrade-build\python\python.exe -B tools/verify_auto_recruit.py --screenshots debug/auto_recruit_validation/samples
.\tools\run_mfa_probe.ps1
```

构建器复用现有D盘Python标准库；只向验证包中安装依赖，不修改共享Python或旧海选环境。官方GUI压缩包位于`D:\插件\MFAAvalonia\MFAAvalonia-v2.16.4-win-x64.zip`；依赖wheel位于`D:\Dependencies\MMleo\mfa-2.16.4\wheels`，没有启用pip下载缓存。版本与校验值位于`tools/mfa_versions.json`。

`verify_mfa_upgrade.py`检查全部入口、选项覆盖、资源加载与实际Python Agent通信，只运行空CountTask，不向游戏发送输入。C#探针使用本机SDK8编译，由.NET10运行，只调用官方GUI的PI模型与输入转换，不初始化Avalonia或打开窗口。

本轮通过：16任务入口、129组选项覆盖、官服/B服资源、配置迁移与版本一致性、实际Agent连接/动作分发、3项官方GUI输入转换；海选37项离线测试、37项截图观察、两轮100连回放及7组起点回放通过。

临时打歌的首次运行及延迟回归：28项坐标、批量触控、停止/异常释放、截图进程通信测试通过；生产Agent在独立空目录中自动初始化坐标，使用虚拟控制器完成七点点击并正常结束，坐标损坏时任务返回失败且零点击。不会修改用户验证包中的校准文件，也不连接真实游戏。

验证结果位于`debug/mfa_upgrade`，包内文件清单位于`upgrade-build/verification-package.json`。离线验证不等同于全部任务已完成实机测试；界面显示及原有任务的游戏行为由用户自行验证。云端CI和其他CPU/系统的发布构建本轮未执行。


## 临时打歌的延迟优化

“临时打歌触控方式”默认“快速多点”，在同一帧命中多个音符时先按下各点，再保持12ms并依次抬起。Win32 使用左键触点顺序触发。可切换为“逐键点按”，按 v0.9.6 的顺序逐个调用框架点击并等待完成。其他打歌任务沿用现有触控方式。

两种模式使用相同的截图、校准和音符检测。暂停和结算由无窗口独立进程`agent/music_status_worker.py`读取最新截图。任务启动先确认当前状态，演奏途中持续处理音符，收到暂停或结束结果时再停手。后台每轮完成后至少间隔250ms，识别过久或进程异常时任务会报错停止。

停止请求与210秒期限在每帧及触控之间检查。按下失败、异常或停止时尝试释放本批所有已按下触点，抬起失败会有限重试。任务退出时会关闭状态识别进程。

本机雷电的快速截图配置保存在验证包`local/music_capture.json`，与界面发现的网络ADB记录分开。打歌启用只负责截图的`agent/music_capture_worker.py`，核对设备地址和UUID后读取雷电EmulatorExtras帧；界面发现丢失扩展参数不会让打歌退回普通ADB截图。截图进程没有触控入口，按键仍由任务当前控制器发送。未配置该文件的环境保持使用任务控制器截图；已有配置失效时明确失败，不静默换设备或改用慢速截图。本机实时预览关闭以减少额外截图竞争。

`local/music_capture.json`是本机配置，不作为所有发布用户的默认值。雷电地址在后台核对，界面选择“雷电模拟器 [0]”即可；重启后PID随识别结果自动更新。通过“启动完整验证版.cmd”打开程序，沿用保存的目标设备即可。

2026-11-13生产Agent只读探针在模拟界面通用ADB记录（Config为空）的条件下读取20帧，快速截图包含进程传输的中位耗时约6.1ms，P90约8.3ms；此前真实任务普通ADB截图中位197.5ms。两次测量不是完整打歌的端到端对比，没有发送游戏按键，不据此承诺命中率或最终输入延迟。报告位于`debug/music_latency/capture_probe/result.json`。

只读截图探针命令为`upgrade-build/python/python.exe -B tools/verify_music_capture.py`；它会连接本机配置的雷电并读取20帧，须在允许访问模拟器截图的环境运行。虚拟按键回归继续使用`verify_music_player.py --agent-package upgrade-build`，不连接真实游戏。


## 雷电自动识别与重复连接归并

验证包的MFA核心库基于官方v2.16.4固定提交构建设备识别适配。启动、刷新、恢复连接时，按雷电实例进程与实际监听端口进行识别，并分别经直连ADB协议和ADB服务核对设备身份。确认同一实例后合并原生识别项与网络别名，显示为“雷电模拟器 [0]”；IP地址在后台处理，编辑详情仍可查看。不再要求用户区分“雷电”和额外IP选项。

雷电多开保留各自索引；其他实际模拟器保留各自选项和明确选择。共享编号串到其他模拟器时，使用经核对的雷电端点；无法核对时不自动选择该未验证入口。实例级MmleoNormalizeLdPlayer开关由完整验证包启动器启用，Windows以外保留官方发现流程。

打歌优先使用本次识别结果的最新截图参数，旧local/music_capture.json只作兼容配置；地址别名仅在实际UUID一致时接受。生产Agent已验证旧PID故意失效时仍使用新识别参数读取20帧，截图中位约5.8ms，未发送游戏按键。

本轮12组设备识别/归并/选择/实际显示转换离线测试、28项打歌回归、16任务与129组选项及3项GUI输入模型检查通过。本机自动发现项加原保存的IP记录共2条，经编译后的归并逻辑得到1条“雷电模拟器 [0]”；未打开GUI，窗口显示仍由用户自行确认。多开与MuMu共存的防误归并覆盖于离线测试，未额外启动其他真实模拟器。

官方库与配置回退位置见debug/mfa_gui_validation/installed.json。包内source-patches/MFAAvalonia-v2.16.4保留GPL许可、官方源码提交和差异补丁；构建源码、脚本及依赖锁定见tools/mfa_gui。构建SDK位于D:\Dependencies\dotnet\runtime\10.0.404，NuGet与下载缓存位于D:\Dependencies\dotnet；启动构建入口为tools/mfa_gui/build_patched_mfa.ps1。官方固定源码压缩包保留于D:\插件\MFAAvalonia，未修改原源码目录、系统PATH或现有.NET安装。
