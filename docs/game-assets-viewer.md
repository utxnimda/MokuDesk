# 游戏资源库 · 模型与动作设计

## 目标与验收

在同一视口确认模型外观、材质和蒙皮形变。打开模型即可查看，选择同目录或其他已登记位置的动作时保留模型与相机。以实际着色画面、动画在不同时间的骨骼变换和蒙皮顶点位移作为验收依据。缺图、部分匹配、无匹配、格式不支持和 WebGL 不可用都要有明确反馈。

## 分层

| 层 | 数据与职责 |
| --- | --- |
| 本地目录与传输 | Worker 复核根 ID、相对路径和文件身份。只为 FBX、OBJ、Unity 文本 .anim、PSK 与 PSA 开放场景分块读取。附近材质与动作按约定目录限量查找，贴图复用受限的图片解码器。文件内的外部绝对地址不产生访问权限 |
| 格式适配 | 采用 Three.js 官方 FBXLoader、OBJLoader 构建场景。Worker 读取常见 Unity 材质及元数据和 OBJ 材料描述。Unity AnimationClip 适配仅解析文本中的 Transform 曲线，保留相对路径、时间、采样率与循环信息 |
| 绑定与播放 | 以场景层级和唯一节点名匹配目标。统一生成 Three.js AnimationClip，按对象身份绑定，使用 AnimationMixer 进行播放、定位、暂停和切换。切换前还原基准姿态。无法匹配时保留可用的模型 |
| 视口 | WebGL2 与 OrbitControls 负责灯光、构图、观察和缩放。独立管理视口生命周期，在后台暂停绘制，替换和关闭时释放几何、纹理、材质、播放器与监听器。保留已有线框作为降级路径 |
| 交互 | 用户在检查器选择动作、指定外部资源或预览贴图。临时选择只属于当前查看会话，不修改源文件、导入设置、库索引和宿主设置 |

## 配对与数据流

1. 选中文件后，检查器按需加载 [SceneViewer](../apps/features/game_assets/frontend/viewer/SceneViewer.vue)。[会话](../apps/features/game_assets/frontend/viewer/useScene.ts)管理当前模型、一个外部动作源及视口。切换动作不会重新加载模型。关闭会话时停止请求后续分块，丢弃已在途的结果。
2. `gameassets.scene.files` 由 [companions.py](../apps/features/game_assets/backend/companions.py) 反查模型，返回贴图、材质描述和警告。上限为 16 个模型、64 张贴图、24 个材质，每次最多检查 4,096 个目录条目，读取 2 MiB 材质及相关文本，查找预算 3.5 秒。原有的 128 条动作提示仅用于识别直接打开的动作。从 0.3.0 起，模型就绪后[动作会话](../apps/features/game_assets/frontend/viewer/motions.ts)通过 `gameassets.scene.motions` 自动分页获取[角色动作列表](game-assets-motions.md)，独立处理取消和刷新。
3. `gameassets.scene.chunk` 每次最多返回 768 KiB 原始数据的 Base64 编码，后续读取带上文件标识、大小和修改时间组成的版本戳。二进制 FBX 首块先检查记录和数组，按块校验 zlib 输出，累计数组不超过 128 MiB。原始文件上限见[预览边界](game-assets.md#预览边界)。这些限额不代表 GPU 或解析器内存峰值。
4. [模型适配器](../apps/features/game_assets/frontend/viewer/model.ts)拦截加载器的贴图请求，使用已枚举的同根文件、可解码的内嵌图片或用户指定的本地主贴图。Unity 导入材质别名与 .mat 的 GUID 关联优先，也支持 OBJ 的 .mtl。保留 FBX 的 Phong 或 Lambert 材质，以通用光照近似呈现颜色、透明度、法线和自发光。外部图使用最长边 1,280 像素的预览图。单模型自动加载至多 24 张图，解析后限制为 2,000 个网格、200 万三角形及 128 个材质。
5. [动作适配器](../apps/features/game_assets/frontend/viewer/animation.ts)处理 FBX 动画栈和 Unity 文本的位移、四元数或欧拉角、缩放。将 Unity 米制位置与旋转映射至 FBX 的单位和坐标系。完整相对路径优先，退回到唯一节点名，重名或缺失时跳过并报告。仅将目标 UUID 和允许的属性写入轨道。每段动作限 4,096 条轨道、20 万个关键帧和 2 小时。
6. [播放器](../apps/features/game_assets/frontend/viewer/player.ts)持有时间、速度和循环状态。按指定时间采样，支持末帧停留。切换片段时撤销原有动作并清理混合器缓存。[视口](../apps/features/game_assets/frontend/viewer/stage.ts)只在播放、相机或画面变化时请求绘制，宿主隐藏页签或文档进入后台时暂停。

## 兼容性

自 0.2.1 起，对有主贴图、UV 且三通道顶点色全部为零的 FBX 网格，查看器只在预览内存中将该空通道设为白色，避免通用材质把贴图乘为全黑。0.3.0 对缺少标准主贴图槽的 @Skin 模型增加有限回退。仅在对应网格均带有角色名前缀，且模型引用同名的唯一 _def、_diffuse 或 _albedo 贴图时，在预览材质上显示该贴图并提示未叠加顶点色。武器网格不自动沿用身体贴图。

对于 FBX 相邻旋转帧，只有四元数分量完全相同时才整理倒序或重复时间戳，在界面提示并保留原始数据。相同时间的冲突姿态仍会报错。PSK 和 PSA 的格式限制见 [ActorX](game-assets-actorx.md)。UE 工程通过[编辑器导出和清单](game-assets-unreal.md)关联同骨架动作。

FBX 预览依赖加载器支持的 7.x 文件，单顶点保留最多四项蒙皮权重。模型与动作需要兼容的骨架。Unity 支持常见文本 Transform 曲线，普通 Hermite 切线按采样率补点，带权和阶跃切线按近似处理。暂不支持二进制 .anim、压缩旋转、纯 Humanoid 肌肉曲线、跨不同骨架重定向、表情形变或材质属性动画。轨道匹配率只表示找到的节点属性数，无法保证两套骨架的初始姿态相同。

## 边界和依赖

沿用 hostApi 1 的具名 RPC，保持单次请求 64 KiB、响应 2 MiB 和 8 秒的宿主限制。前端拒绝外部 URL，所有依赖随包离线交付。不执行材质脚本、动画事件或工程代码。保持插件数据版本 1，旧版索引按需重建。模型预览使用通用光照，项目自定义 Shader、Humanoid Avatar 重定向及引擎物理不属于此预览。

优先复用 [Three.js 的 FBXLoader](https://threejs.org/docs/pages/FBXLoader.html)、[AnimationMixer](https://threejs.org/docs/pages/AnimationMixer.html) 与 [LoadingManager](https://threejs.org/docs/pages/LoadingManager.html)。Unity 曲线绑定参考官方 [AnimationClip.SetCurve](https://docs.unity3d.com/ja/current/ScriptReference/AnimationClip.SetCurve.html) 和 [坐标与旋转说明](https://docs.unity3d.com/cn/2022.3/Manual/QuaternionAndEulerRotationsInUnity.html)。不分发 Unity、Autodesk SDK 或项目素材。锁定依赖版本，随包保留所用第三方代码要求的许可声明。

前端使用 three 0.188.0 与官方附加模块，包括 OBJLoader、OrbitControls。Three.js 与加载器使用的 fflate 0.8.4 采用 MIT 许可，Earcut 3.0.2 采用 ISC 许可。[许可声明](../apps/features/game_assets/frontend/public/THIRD-PARTY-NOTICES.txt)随包置于 frontend 目录，同时包含 Vue 与 Lucide 声明。依赖升级时应核对实际内嵌版本并同步声明。

同目录的 [RUNTIME-LICENSES.txt](../apps/features/game_assets/frontend/public/RUNTIME-LICENSES.txt) 收录项目许可与冻结 Worker 所用 Python、OpenSSL、Pillow 和 PyInstaller 的许可。更新构建环境时需按实际随包分发的运行库核对该文件。
