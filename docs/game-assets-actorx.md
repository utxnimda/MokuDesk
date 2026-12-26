# 游戏资源库 · Unreal ActorX

## 使用

打开标准 `.psk` 骨骼网格。把与材质同名的主贴图放在模型旁或 Textures 等已有贴图目录中，在动作列表选择配套的 `.psa`。一个 PSA 可以容纳多个序列，播放后可切换文件内的片段。蓝图、状态机、骨架重定向和游戏包解压不属于此适配器的能力。现代 UE 工程的原始 `.uasset` 走[独立预览导出流程](game-assets-unreal.md)。

## 读取和播放

[解码器](../apps/features/game_assets/frontend/viewer/actorx.ts)按 [ActorX 文件结构说明](https://wiki.beyondunreal.com/PSA_file)独立实现，复用 Three.js 的 SkinnedMesh、Skeleton 和动画轨道。坐标与父子旋转的处理参照 [PSK 导入约定](https://github.com/DarklightGames/io_scene_psk_psa/blob/master/io_scene_psk_psa/psk/importer.py)和 [PSA 导出约定](https://github.com/DarklightGames/io_scene_psk_psa/blob/master/io_scene_psk_psa/psa/builder.py)。没有打包第三方导入器或引擎资源。

- PSK 使用 16 位索引，兼容 12 和 16 字节的楔记录。每个楔保留独立 UV，并复用其几何点上最强的四个骨骼权重。权重归一化，按材质分组并重算法线。材质名只参与本地贴图匹配，不执行材质脚本。
- 原始坐标映射为 `(Y, Z, X)`，使 Z 轴朝上、X 轴朝向正面相机。根骨旋转与子骨旋转分别处理，子骨的局部旋转取共轭。模型和动画使用相同规则。
- PSA 按序列起始帧、帧数和骨骼数定位每个关键帧，按序列的 AnimRate 等间隔采样。骨骼名与层级参与绑定，原始字串不作为轨道表达式。支持完整骨架的位移和旋转，不支持非标准缩放扩展或压缩轨道。

## 有界读取

每个文件最多 32 MiB、64 个区块、1,024 根骨骼，层级深度不超过 128。模型最多 65,536 个点和同样数量的楔、50 万个三角面、128 个材质及 100 万条权重记录。每个 PSA 最多 512 个序列，序列数与骨骼数乘积不超过 16,384。原始位移与旋转关键帧对每段最多 10 万组，总计 80 万组。采样率最高 240 fps，单段时长不超过两小时。异常长度、越界索引、无效层级和非有限数值会触发错误提示。

[自动化测试](../tests/frontend/game-assets-actorx.test.ts)生成小型 PSK 和多序列 PSA，验证按需载入、切换片段、实际蒙皮顶点位移、材质与 UV、损坏文件拒绝。合成样本不能覆盖所有 ActorX 导出器的变体。
