# 历史归档与媒体说明

本文件整理 MokuDesk 架构演进与内置桌宠素材的技术规格（完整验证详情见 [验证记录](verification.md)）。

## 内置桌宠素材规格

- **阿沐（`amu-01`）**：
  - `loop.png`：768×768、80 帧、24 FPS、约 3.333333 秒循环骑行透明 APNG。
  - `still.png`：同画布静态形象。
  - `thinking.webm`：768×768、145 帧、24 FPS、约 6.042 秒透明前景 VP9 WebM（托腮思考动作），`thinking-still.png` 为对应透明首帧。
- **动态自定义桌宠**：通过宿主 `<data_root>/companions/<custom-id>/` 目录与只读随机 nonce 回环服务动态注册并在主窗、宠物窗、菜单窗三端实时同步，配套独立模块 `companion-studio`（「桌宠工坊」）。

## 常用本地校验命令

```powershell
npm run check                  # 版本、类型、架构边界、前端与后端全量单测
npm run desktop:test           # Rust 宿主单元测试
npm run test:media-manager     # 作品管理器独立回归
npm run build                  # 构建宿主 NSIS 安装器与便携目录
npm run build:edition:minimal  # 构建独立最小版发行目录
```
