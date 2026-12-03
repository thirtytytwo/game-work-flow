# VFX Bridge 跨引擎特效工作台

桌面工作台可导入 Godot、UE5 Niagara 和 Unity Shuriken 特效，逐层编辑和预览，并将参数和 PNG 图集保存为可继续编辑的 JSON 工程。原有命令行转换器与客户端共用同一份中间格式。

## 启动桌面客户端

Windows 便携版的入口是 `build/desktop/VFX Bridge/VFX Bridge.exe`。保留旁边的 `_internal` 目录，也可以解压 `build/VFX-Bridge-Windows.zip` 后运行。便携版内含 Qt、Python 和固定版本的 UAssetGUI。读取 Niagara 二进制包需要 .NET 8 Desktop Runtime。以下命令适用于从源码启动。

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-studio.txt
.\tools\setup-decoder.ps1
.\.venv\Scripts\python.exe -m vfxbridge studio
```

启动时显示可编辑的四层星环特效。点击「导入特效」、拖入文件，或通过「文件 → 打开示例」查看三种引擎的样例。命令行也可以在 `studio` 后附上文件路径。

| 输入来源 | 可导入的内容 |
| --- | --- |
| Godot 4 | 文本 `.tscn` 中的 CPUParticles3D、GPUParticles3D。内嵌粒子材质和可解析的 PNG 随工程保存 |
| UE5 Niagara | UE 5.1 未烘焙、单版本内嵌发射器的 NiagaraSystem `.uasset`，以及引用兼容系统的 `.t3d` 和场景包 `.zip`。Oodle 压缩的纹理需要本机 UE 解码库 |
| Unity Shuriken | Force Text 序列化的 `.prefab`、`.unity`。读取内嵌 ParticleSystem 的层级、位置与朝向、寿命、初速、尺寸、速率、定时爆发、形状和颜色键。放在源工程的 Assets 内导入，可以按 GUID 读取常见材质的主 PNG。外部实例可打开原预制体或先解包副本。VFX Graph 和二进制素材超出此导入器的范围 |
| 工作台工程 | `vfxbridge/1` JSON，包含各层数据、导入说明与内嵌贴图 |

在左侧选中发射器即可编辑。勾选可见性和「仅预览选中层」只影响视口。在右侧按 Enter 或移出输入框应用参数，点击「爆发事件」或「寿命颜色键」打开表格。「层数据」可修改当前层的全部 JSON 字段，包括 HDR 颜色、纹理图集播放参数及源引擎的附加数据。「添加 / 替换 PNG 贴图」可直接为当前层指定面片图像。修改支持撤销、重做。

视口支持拖动旋转、滚轮缩放、双击适配和时间轴拖动定位。预览按中间格式模拟粒子运动、寿命着色与图集播放，在高粒子量时抽样显示。自定义材质、网格、碰撞和未映射的模块请查看各层的「导入说明」，并回到目标引擎核对最终表现。

用「保存工程」写入 `.vfx.json`，或用「文件 → 导出到引擎」生成 Godot 场景和受支持的 UE 输出。Unity 本轮提供导入。要复验桌面操作或重新打包，可以运行以下命令。桌面验证在离屏窗口中执行。

```powershell
.\.venv\Scripts\python.exe tools/verify_studio.py
.\.venv\Scripts\python.exe -m pip install pyinstaller
.\.venv\Scripts\python.exe -m PyInstaller --distpath build/desktop --workpath build/pack tools/studio.spec
```

## 已验证的结果

| 源特效 | 实际执行的往返 | 核对结果 |
| --- | --- | --- |
| Godot 官方 3D Particles 演示中的 CPU 爆发 | 原场景 → JSON → Niagara `.uasset` → JSON → Godot 原生场景 | 从 UE5 参数区独立读到 400 粒、约 1.3 秒、400 cm/s。Godot 4.5.1 加载回程场景后读到 4 m/s |
| VFXBook 的 UE 5.1.1 SimpleBurst | Niagara `.uasset` → JSON → Godot 原生场景 → JSON → 同一 Niagara 模板 | Godot 加载出 1000 粒、5 秒、10–15 m/s，并渲染出运动画面。回到这份模板后，文件 SHA-256 与作者原件一致 |
| Godot 官方演示中的 GPU 烟雾 | 原场景 → JSON → Niagara `.uasset` → JSON → Godot 原生场景 | 每秒约 66.67 粒、寿命 1.5 秒、速度 1–2 m/s。核对了尺寸、方向、锥角、重力和起始颜色。独立检查了 UE 编辑曲线的 6 个键和两份 27 点透明度采样表 |
| VFXBook 的 UE 5.1.1 FirstNiagaraSystem 喷泉 | Niagara `.uasset` → JSON → Godot GPU 粒子 → JSON → 同一 Niagara 模板 | Godot 实测每秒约 90 粒、寿命 1.4–1.75 秒、初速 5–8.5 m/s、锥角 32°、竖直加速度 −9.8 m/s²，完成实际渲染。回程文件与作者原件逐字节一致 |
| VFXBook 的 ExplosionSystem | 五发射器 Niagara 系统 → Godot 运行并重新保存场景 → 单个原生 Niagara 系统 | 角色层立即启动，其他四层在第 1 秒发射。爆发和烟雾两张图集各为 2048 × 2048，Godot 读回的像素与作者原 PNG 一致。未改参数时，回程系统与原件逐字节一致 |
| Godot 烟雾与爆发组合 | 两个发射器 → 两个 Niagara 系统、场景放置和三份美术资产 → Godot | 从系统读回速率与数量，从 NiagaraActor 读回位置。沿渲染器、材质实例及父材质找到 Texture2D，其像素与 Kenney 原烟雾一致 |
| 完整 Godot 官方 3D Particles 场景 | 16 个发射器 → 16 个 Niagara 系统及 T3D → Godot 场景 | Godot 引擎分别加载原场景与回程场景，逐层核对名称、全局位置和爆发数量或平均速率。物理碰撞、力场及材质差异详见报告 |
| Godot 重新保存的动画图集 | 爆发和烟雾两层 → 全新 UE 系统、Texture2D、材质和实例 → JSON | 回读 `GodotAtlases.zip` 中两套原生资源，分别得到 8 × 5 和 8 × 8 的图集，逐像素与输入一致，两层共用一个加法混合父材质 |

**UE5 编辑器加载、编译、播放及跨引擎画面对比待验。** Godot 已实机渲染爆发和烟雾，记录了两帧使用的图集格子。角色网格、碎片顶点动画和自定义火花着色器仍需重建。用原 Niagara 图作为基底可以保留这些原生依赖。

## 从一个真实文件开始

在仓库根目录运行，使用 Python 3.10 或更高版本。Godot 文本转换只用 Python 标准库。UE5 二进制转换使用 UAssetGUI 1.0.3 和 .NET 8 Desktop Runtime。本工作区已准备好解码器，新的 Windows 检出可运行 `tools/setup-decoder.ps1` 获取并校验固定版本，也可以通过 `--uasset-tool` 或环境变量 `UASSETGUI` 指定可执行文件。[UAssetGUI 官方发布](https://github.com/atenfyr/UAssetGUI/releases/tag/v1.0.3)

查看场景中的发射器。官方演示包含 16 个 CPU 或 GPU 粒子节点，可以单独选择其中一个。

```powershell
python -m vfxbridge inspect samples/godot/test.tscn
python -m vfxbridge extract samples/godot/test.tscn --select Testers/CPUParticlesExplosion/CPUParticles3D -o build/explosion.vfx.json
```

如需生成带纹理的 UE 原生场景包或运行完整验证，先执行 `python -m pip install -r requirements-textures.txt`。读取作者使用 Oodle 压缩的 UE 图集需要本机 UE 自带的解码库。Windows 支持通过 `UE_ENGINE_ROOT` 指定 UE 安装根目录，或通过 `VFXBRIDGE_OODLE` 指向 `oo2core_9_win64.dll`。转换器从 Texture2D 的源数据负载解码，样例附带的作者 PNG 用于独立比对。

编辑 JSON 后，同一份文件可以分别输出到两个引擎。

```powershell
python -m vfxbridge export build/explosion.vfx.json --to godot -o build/explosion.tscn
python -m vfxbridge export build/explosion.vfx.json --to ue5 -o build/converted/Content/VFX/FX_Explosion.uasset
```

例如把 `emitters[0].bursts[0].count` 改为 240，再次导出后用 `inspect` 读取新文件即可核对。生成的 `.tscn` 可拖入 Godot 4 的 3D 场景。对于 UE，输出到 `Content/VFX/FX_Explosion.uasset` 时工具同时写入内部包路径 `/Game/VFX/FX_Explosion`、对象名和资产注册信息。将输出的 `Content` 合并到工程的同名目录即可保留此路径。目录和对象名可使用中文、英文字母、数字及下划线。输出路径未指定 `Content` 时，自定义名称默认对应 `/Game/VFXBridge`，使用作者的原文件名则保留原包路径。

反向转换也可以用一条命令完成。

```powershell
python -m vfxbridge convert samples/ue5/SimpleBurst.uasset --to godot -o build/niagara.tscn
python -m vfxbridge convert samples/ue5/FirstNiagaraSystem.uasset --to godot -o build/fountain.tscn
python -m vfxbridge convert samples/godot/test.tscn --select Testers/GPUParticlesSmoke/GPUParticles3D --to ue5 -o build/converted/Content/VFX/SmokeFX.uasset
```

命令会列出提取和导出的差异。`--strict` 可在有差异时返回非零退出码并保留已有输出。`inspect --json` 打印完整 IR，Niagara 源文件还会保留读到的带名称参数，便于判断哪些值尚未参与映射。

## 多发射器特效

保留已有 Niagara 图时，把原系统作为基底。下面的样例含角色、碎片、爆发、烟雾和火花五层，可在 IR 中只编辑烟雾层，再保存为一个新系统。

```powershell
$base = 'samples/ue5/Content/CH_10/CH_10_03_Explosion/ExplosionSystem.uasset'
python -m vfxbridge extract $base -o build/layers.json
python -m vfxbridge export build/layers.json --to godot -o build/layers.tscn
python -m vfxbridge export build/layers.json --to ue5 --base $base -o build/converted/Content/VFX/LayeredFX.uasset
```

`--base` 按启用发射器的原名匹配并修改已有脚本参数，支持基底中实际存在的发射率、数量范围、时间、位置、寿命、速度等输入。工具重新解析所有发射器，任何一层与请求不符便取消写入。新增模块、增删发射器和改变图结构可使用编辑器脚本。自带的五层素材可通过来源哈希自动找到基底。自己的素材在回程时用 `--base` 指定源包。新系统仍引用基底使用的模型和材质，需要将它们保存在原 `/Game` 路径。验证目录 `from-layered/Content` 附有改过的系统及其 13 份工程依赖。

没有匹配的原图时，可以把多个发射器放进同一个 UE 场景包。`.zip` 内含各层的原生 `.uasset`、场景放置 `.t3d` 和模板许可。在目标 UE 工程中合并 `Content`，将 T3D 内容粘贴到关卡视口即可请求编辑器创建 NiagaraActor。放置文件和资产引用已经离线核对，编辑器粘贴与播放待验。多个爆发事件或同层的连续发射与爆发会拆成独立 Actor，回程时可单独编辑。

```powershell
python -m vfxbridge convert samples/godot/test.tscn --to ue5 -o build/GodotLayers.zip
python -m vfxbridge convert build/GodotLayers.zip --to godot -o build/placed-layers.tscn
```

如只需烟雾和爆发，可在转换命令中同时传入 `--select Testers/GPUParticlesSmoke/GPUParticles3D` 和 `--select Testers/CPUParticlesExplosion/CPUParticles3D`。层顺序沿用源文件。

也可直接读取位于工程目录内的 T3D。当前读取独立 NiagaraActor 的系统引用、标签与平移，场景包回程从每个实际引用的 Niagara 文件提取粒子数据。

**带面片贴图的特效优先使用 `.zip` 输出。** 场景包的 `Content/VFXBridge/…/Art` 含 UE 原生 Texture2D、Material 和 MaterialInstanceConstant，渲染器通过包引用使用材质实例。`SourceArt` 含可重新导入的 PNG，可与 `Content` 一起解压到目标项目根目录。相同纹理只写一次。当前通用材质支持普通透明、加法混合、图集行列和随归一化寿命播放一轮，独立 RGB 着色、自定义速率及相位的差异会在导出时列出。

## IR v1 与转换边界

`format` 固定为 `vfxbridge/1`。`source` 保存引擎、原文件名和 SHA-256。`emitters` 的每个元素描述一个发射器。`notes` 记录该发射器需要复核的来源属性。

| 字段 | 含义 |
| --- | --- |
| `duration`、`loop`、`rate`、`bursts` | 活动周期秒数、是否重复、每秒发射量、周期内的爆发事件。事件的 `count` 为数量，有 `min_count` 时每次在两者之间取整数 |
| `delay`、`repeat_delay` | 可选的首次启动等待和两轮之间的等待，单位为秒，默认零 |
| `lifetime`、`speed`、`size` | 最小值与最大值。单位依次为秒、米每秒和米 |
| `space`、`position`、`direction`、`spread` | 模拟空间、位置、速度轴向和以度计的扩散半角。坐标约定为右手系，+X 向右、+Y 向上、−Z 向前 |
| `shape`、`gravity`、`drift` | 点、球体、球壳或盒状发射区域，以及加速度和定向漂移 |
| `color`、`gradient` | 起始 RGBA 和按归一化寿命排列的颜色键。HDR 颜色可大于 1 |
| `sprite`、`textures` | 发射器引用 PNG 的 SHA-256，记录混合方式、图集行列、按秒或按寿命计时、速度、起始相位和循环。效果级纹理表包含尺寸及 Base64 PNG，可随 JSON 独立传递 |

**Godot 输入**支持文本 `.tscn` 的 CPUParticles3D 和使用内嵌 ParticleProcessMaterial 的 GPUParticles3D。选择单一节点时，平移包含源场景父节点的位置，可在 IR 中把 `position` 设为零以作为独立特效使用。复杂父级变换、外部处理材质、碰撞、子发射器、阻尼和自定义 shader 会影响还原程度。

**Godot 输出**生成内嵌资源的场景。爆发和整数容量的连续发射使用 CPUParticles3D。循环发射且速率乘以最大寿命为小数时，使用 GPUParticles3D 和 `amount_ratio` 保留平均速率。喷泉使用 158 个粒子槽。若循环周期与寿命不同，恒定速率的循环发射器会把周期保存在节点元数据中，供再次提取。生命期、发射率、速度和颜色均可从 Godot 粒子属性读取。

**UE5 输入**支持本次验证的 UE 5.1 未烘焙 NiagaraSystem 包和单版本内嵌发射器。解码器按脚本归属与变量类型读取 Rapid Iteration 参数，并沿实际引脚连线解析速度随机范围和透明度曲线。读取发射器的循环模式、寿命范围、形状、锥角、起始颜色和重力。绑定运行时用户变量的速率、自定义模块及其他序列化版本超出本次验证范围。

Godot 对定时、随机数量及重叠爆发使用场景内嵌的播放脚本。模板粒子节点提供运动、尺寸、颜色及容量，脚本按时间表生成实例。重新提取时读取节点属性和实际播放脚本使用的时间表。

**UE5 默认单发射器输出**根据发射方式选用 MIT 授权的原生图。多发射器可以使用上面的基底或场景包路径。

- 瞬时爆发使用 SimpleBurst，支持一次爆发的数量与时间、系统周期、统一粒子寿命和速度范围。随机寿命取均值。球面速度分布、位置、尺寸、材质、颜色和循环策略沿用模板。
- 连续发射使用 FirstNiagaraSystem，支持恒定发射率、循环周期、随机寿命、初速、尺寸、初始颜色、锥角、重力和球体或球壳。透明度变化同时写入编辑用曲线和采样表，修改后的曲线最多使用 6 个线性键。盒状区域近似为外接球。材质、阻力和锥内速度权重沿用模板，变色渐变的 RGB 部分需在 UE 中重建。
- 导出自定义名称时会回读包头、注册信息、包尾及全部导出对象的原始数据。命令输出的差异会指出特效在目标引擎中需要复核的属性。

**更复杂的 Niagara 输出**可以生成编辑器 Python 脚本。脚本针对 UE5.7 的 Niagara、Python Editor Script Plugin 和 Cascade To Niagara Converter 接口，构造多发射器、连续发射、形状、加速度及颜色曲线，使用目标工程的默认粒子材质。在 UE 的 Tools 菜单运行生成的脚本后，资产将保存到 `/Game/VFXBridge`。本机已检查脚本生成与 Python 语法，编辑器执行待验。

```powershell
python -m vfxbridge export build/explosion.vfx.json --to ue5 -o build/create_niagara.py
```

## 复验与预览

```powershell
python tools/verify.py --render
```

验证脚本查找本次使用的 `.work/godot` 便携版。其他工作区可以用 `--godot 路径` 指定 Godot 4 控制台程序。去掉 `--render` 可运行无界面资源检查。外部素材的导入在测试副本中进行。

结果写入 `build/verification/`。`report.json` 记录实测值、资产路径、哈希及转换差异。在 Godot 中打开 `godot/project.godot`，选中 `atlas-preview.tscn` 按 F6 可播放五层爆发。`preview.tscn` 和 `fountain-preview.tscn` 分别显示单层爆发和喷泉。图集截图位于 `godot/atlas-preview_74.png` 和 `godot/atlas-preview_94.png`，报告记录这两帧中爆发和烟雾各自使用的图集格子。`GodotDemo.zip` 是从 16 层原场景导出的 UE 原生场景包。`from-ue5/Content/` 包含沿原资源路径写回的 Niagara 包。

## 素材来源与商用许可

源场景、三个 Niagara 样例及五层样例的工程依赖均来自 MIT 许可仓库，可商用，分发素材或其衍生版本时保留各自的版权与许可声明。Godot 示例中的 Kenney 纹理使用 CC0。固定提交、原始路径、许可证位置和校验值见 [素材清单](samples/sources.json)。

- Godot 官方 3D Particles，版权声明位于 `samples/godot/LICENSE.md`，附带纹理声明位于 `samples/godot/kenney/LICENSE.txt` 与 `samples/godot/checker.LICENSE.md`。[固定版本的原场景](https://github.com/godotengine/godot-demo-projects/blob/281a99f02178db944bcddef39aa694e3bfbe354a/3d/particles/test.tscn) · [Kenney Particle Pack](https://kenney.nl/assets/particle-pack)
- Takuya Musha 的 VFXBook，版权声明位于 `samples/ue5/LICENSE`。原生导出的包基于作者的对应模板。[SimpleBurst](https://github.com/mushe/VFXBook/blob/026dce81faf08b47fda59b418e7cf7c91faed4f4/Content/CH_07/CH_07_05_SimpleBurst/SimpleBurst.uasset) · [FirstNiagaraSystem](https://github.com/mushe/VFXBook/blob/026dce81faf08b47fda59b418e7cf7c91faed4f4/Content/CH_07/CH_07_01_FirstNiagara/FirstNiagaraSystem.uasset) · [MIT 许可](https://github.com/mushe/VFXBook/blob/026dce81faf08b47fda59b418e7cf7c91faed4f4/LICENSE)
- 五层组合爆发位于同一固定提交的第十章，依赖沿 UE 原始包路径存放在 `samples/ue5/Content`。[ExplosionSystem 原资产](https://github.com/mushe/VFXBook/blob/026dce81faf08b47fda59b418e7cf7c91faed4f4/Content/CH_10/CH_10_03_Explosion/ExplosionSystem.uasset)

