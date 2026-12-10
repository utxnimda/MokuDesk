# 宠物资源说明

## 内置角色：星月 阿沐（`amu-moon`）

- **默认循环（`idle`）**：384×384 RGBA 透明 APNG（`idle.png`，42 帧、12 FPS、3.486 秒待机呼吸与歪头循环）与同画布静态图（`still.png`）。
- **挥手打招呼（`wave`）**：384×384 RGBA 透明 APNG（`wave.png`，26 帧、12 FPS、2.158 秒）。
- **AI 工作（`thinking`）**：384×384 RGBA 透明 APNG（`thinking.png`，48 帧、12 FPS、4.000 秒无缝循环），由星月 阿沐参考图生成电脑前使用 AI 工作动作视频，经边缘连通抠图与全局去绿溢色封装。
- 详细参数与 SHA-256 见 [SOURCES.md](../apps/features/companion/assets/amu-moon/SOURCES.md)。原视频与中间产物不进入源码仓库或安装包。

## 素材制作规范

1. 核对角色构图、动作区间、源帧率与循环要求；基础 `still` 与 `idle` 必需，其他额外动作（`walk` / `wave` / `sleep` / `thinking`）仅在独立素材实际存在时显示入口，不得用已有循环冒充多动作。
2. 同角色所有动作与静态图共享同一联合包围盒与贴底基线，确保暂停与点击互动切换时无像素跳动。
3. 透明 APNG 使用 Pillow 封装时必设 `disposal=1`（`APNG_DISPOSE_OP_BACKGROUND`）与 `blend=0`，并在棋盘底、浅色底、深色底以及 96 / 160 / 256 px 真实尺寸下核验边缘。
4. 源码遵循仓库根 `LICENSE`（MIT）；人物立绘与动图素材版权归原作者所有，未经授权不得单独提取作商业再分发。

## 动态自定义桌宠与「桌宠工坊」（`companion-studio`）

宿主提供 `<data_root>/companions/<custom-id>/` 动态自定义桌宠目录与只读回环随机 nonce 资源服务，主界面、独立桌面宠物窗和右键菜单窗在 `companions-changed` 事件下实时同步加载，无需重编译宿主。

独立页签包 **`companion-studio`（「桌宠工坊」）**（`apps/features/companion_studio`）通过模块 SDK 可选 `companions` 能力与宿主交互，支持将一张角色立绘经由：
1. **通用 AI API**（复用宿主已配置 API，可选视觉模型先写分镜提示词，再生成动作精灵表）；
2. **免费开源模型渠道**（智谱 `cogvideox-flash` / `cogview-3-flash`、硅基流动 `FLUX.1-schnell` / `Kolors` / `Wan2.1-I2V`、魔搭及自定义兼容接口，Key 由独立 Windows DPAPI 命名空间托管）；
3. **本地参考视频 / 精灵表直转**（系统 `ffmpeg` 解帧 + 纯 Pillow 边缘连通抠图、脚底基线对齐与 `disposal=1` 透明 APNG 封装）。

生成后支持在棋盘格/浅/深三种底色和 96/160/256 px 真实尺寸下验收、零 AI 成本重新调整抠图参数与帧率，并一键注册到 MokuDesk 桌宠列表。
