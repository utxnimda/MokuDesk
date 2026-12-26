# 在游戏资源库查看 Unreal Engine 的骨骼动作

已有模型和动作 FBX 时，直接在资源库打开模型即可。模型旁的 `Animations` 目录适合单角色，保留不同角色各自的子目录可避免混淆。Epic 的[第一人称模型示例](https://dev.epicgames.com/documentation/unreal-engine/implementing-your-character-in-unreal-engine?lang=en-US)和[配套动作示例](https://dev.epicgames.com/documentation/en-us/unreal-engine/adding-character-animation-in-unreal-engine)提供了一组用于检查的 FBX 文件。第三方素材不随插件分发。

## 从 UE 工程的 .uasset 打开

首次需在可信的本地 UE 工程内生成一次预览。独立脚本 [export_unreal.py](../apps/features/game_assets/tools/export_unreal.py) 使用 Unreal Editor 自带的导出器，位于源码的工具目录。它不进入插件 Worker，MokuDesk 不会自行启动编辑器或执行工程代码。

1. 在 Unreal Editor 启用 **Python Editor Script Plugin**，按编辑器提示重启。等待资源注册表加载完成，保存待查看的模型、骨架和动作。
2. 在内容浏览器中选中一个位于 `/Game` 下的 **Skeletal Mesh**。选择「文件 → 执行 Python 脚本」并打开上面的脚本。也可在编辑器控制台执行 `py "脚本的绝对路径/export_unreal.py"`。运行方式见 [Epic 的编辑器 Python 指南](https://dev.epicgames.com/documentation/en-us/unreal-engine/scripting-the-unreal-editor-using-python)。
3. 在 Output Log 查看导出的模型包名、动作数和保存位置。若取消或报错，先检查未保存的资源、导出器日志、可用空间和目录权限。
4. 在 MokuDesk 游戏资源库添加**同时包含 Content 和 Saved 的工程目录**。打开原来的骨骼网格体 `.uasset`，从动作列表直接点选播放。也可只添加生成的角色目录，打开其中的 FBX 独立预览。

模型、骨架、动作内容或动作集合变化后重新运行脚本，关闭并重新打开预览。原工程入口会在打开时检查模型，在切换时检查对应动作。新增动作需要重新导出才会进入列表。单独添加导出目录只能浏览当时的快照。

## 关联与输出

脚本通过 [AssetRegistry](https://dev.epicgames.com/documentation/en-us/unreal-engine/python-api/class/AssetRegistry?application_version=5.6) 查询项目 `/Game` 内的 AnimSequence。优先按注册表的 Skeleton 标签排除其他骨架，再读取对象，确认动作与模型引用同一个 Skeleton。缺少标签时直接进行对象检查。共享同一骨架的多个角色可看到同一批动作。兼容但不同的 Skeleton、动画蓝图、Montage 和插件挂载点不在本次导出范围。

脚本使用 Epic 的 [AssetExportTask](https://dev.epicgames.com/documentation/en-us/unreal-engine/python-api/class/AssetExportTask?application_version=5.6)、[SkeletalMeshExporterFBX](https://dev.epicgames.com/documentation/en-us/unreal-engine/python-api/class/SkeletalMeshExporterFBX?application_version=5.6) 与 [AnimSequenceExporterFBX](https://dev.epicgames.com/documentation/en-us/unreal-engine/python-api/class/AnimSequenceExporterFBX?application_version=5.6) 生成骨骼网格与动作。该步骤只导出 FBX，不烘焙 UE 材质图、贴图或蓝图逻辑。需要原生材质及完整引擎行为时请在 UE 编辑器内查看。

以 `/Game/Characters/Mage/SK_Mage` 为例，输出布局如下。

```text
Saved/MokuDesk/UE/Characters/Mage/SK_Mage/
  SK_Mage.fbx
  MokuDesk.ue.json
  Animations/
    A_Run.fbx
    <来源目录摘要>/A_Attack.fbx
```

重名动作按来源目录区分，保留原名。清单版本 1 记录 Skeleton 对象路径、模型与各个动作的原始包名、输出相对路径、大小和修改时间。每个 FBX 最多 64 MiB，清单最多 4 MiB。脚本在工程 Saved 下暂存，全部导出成功后再切换。已存在的同模型完整预览会保留到 `Saved/MokuDesk/History`，多次导出会占用额外磁盘空间。发现未知文件、链接、已有文件被改动或清单异常时拒绝替换。

Worker 从已登记位置内选择的路径推导预览目录。仅允许读取固定清单，原始动作包名只能匹配同一工程 `Content` 下同名 `.uasset` 的文件状态。文件戳用来发现变化，不提供内容签名。该流程不解析烹饪包、加密内容或任意 UE 二进制。

## 验证范围

脚本对照 UE 5.6 Python API 开发。自动测试以模拟编辑器接口和真实临时目录检查关联、重名、导出中断、版本切换、链接、清单及文件变化。真实 Unreal Editor 导出及不同引擎版本的兼容性仍需在对应工程内验证。Epic 的教程 FBX 测试只覆盖交换文件的发现与播放。
