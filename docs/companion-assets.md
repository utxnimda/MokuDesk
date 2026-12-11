# 桌宠资源与「桌宠工坊」说明

## 1. 内置角色：星月 阿沐（`amu-moon`）

所有动作统一为 `384×384` RGBA 透明 APNG，共享同一包围盒与脚底基线（切换零抖动）：

- **待机循环（`idle`）**：`idle.png`（42 帧、12 FPS）及静态图 `still.png`。
- **挥手打招呼（`wave`）**：`wave.png`（26 帧、12 FPS）。
- **AI 工作 / 用电脑（`thinking`）**：`thinking.png`（48 帧、12 FPS、4.0s 无缝循环）。
- **开心吃饭（`eat`）**：`eat.png`（48 帧、12 FPS、4.0s 无缝循环）。

> 详细帧区间与 SHA-256 见 [SOURCES.md](../apps/features/companion/assets/amu-moon/SOURCES.md)；原始视频与中间帧不进入 Git。

---

## 2. 透明素材制作硬规范

- **必需与可选动作**
  - `still.png` 与 `idle.png` 必需；额外动作必须有独立素材文件，禁止复用同一文件冒充多动作。
- **APNG 透明封装参数**
  - 使用 Pillow 封装必须设置 `disposal=1`（`APNG_DISPOSE_OP_BACKGROUND`）与 `blend=0`。
  - 误用 `disposal=2` 会导致透明帧残影或跳帧。
- **多底色与多尺寸验收**
  - 交付前须在棋盘底、浅色底、深色底以及 `96 / 160 / 256 px` 实际尺寸下检查边缘溢色。
- **版权边界**
  - 源码按仓库 MIT 许可开源；内置人物立绘与动图仅限本项目演示与个人本地使用，禁作商业提取。

---

## 3. 动态自定义桌宠与「桌宠工坊」（`companion-studio`）

宿主监听 `<data_root>/companions/<custom-id>/` 并提供只读回环 nonce 资源服务，注册后主工作台、桌面悬浮窗与右键菜单实时同步换人，无需重启宿主。

独立页签 **`companion-studio`** 支持 3 种制作方式：

- **通用 AI API 生成**
  - 复用宿主通用 AI 连接，可选视觉模型先写分镜提示词再生成动作精灵表。
- **免费开源模型渠道**
  - 支持智谱 `cogvideox-flash`、硅基流动 `FLUX.1-schnell / Wan2.1-I2V`、魔搭及自定义兼容接口。
  - 渠道 API Key 由独立 Windows DPAPI 命名空间加密托管。
- **本地参考视频 / 精灵表直转**
  - 调用系统 `ffmpeg` 解帧，通过纯 Pillow 边缘连通抠图、去溢色、基线对齐直接封装透明 APNG。
  - 支持零 AI 成本实时重调色差容差、羽化与帧率，一键注册到 MokuDesk 桌宠列表。
