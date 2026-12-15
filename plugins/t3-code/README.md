# T3 Code 页签（`t3-code`）

独立的 MokuDesk `hostApi: 2`（`webApp: true`）页签包（当前版本 `0.3.1`），通过本地回环反向代理、源码仓编译调度与进程托管完整承载开源 Coding Agents 控制面 **[T3 Code](https://t3.codes/)**。

- 官方上游仓库（MIT）：[pingdotgg/t3code](https://github.com/pingdotgg/t3code)
- 推荐配套 Fork 仓：[utxnimda/t3code](https://github.com/utxnimda/t3code)
- 完整架构、源码编译与使用指南：[docs/t3-code.md](../../docs/t3-code.md)

> **第三方声明**：本页签仅封装 T3 Code 的本地源码仓编译、进程托管、反向代理、样式融合、独立窗口交接与 MokuDesk 跨页签 MCP 桥接，**非 T3 Tools Inc 官方出品或背书**；包体内不包含也不再分发 T3 Code 源码或二进制。

## 推荐安装与使用（本地 Fork 源码仓）

```powershell
# 1. 构建并导入页签包到本机 MokuDesk 收件箱
npm run test:t3-code
npm run plugin:ops -- build --id t3-code
npm run plugin:ops -- import --id t3-code

# 2. 克隆推荐 Fork 源码仓到独立平级目录（需 Vite+ `vp`）
git clone --depth 1 -c core.longpaths=true https://github.com/utxnimda/t3code.git D:\MyWorkspace\t3code
```

在 MokuDesk 打开 **T3 Code** 页签 →「设置与日志」：
1. 将 **T3 Code 程序来源** 切为「本地源码仓 / 自定义入口」，填入 `D:\MyWorkspace\t3code` 并保存。
2. 在「T3 Code 本地源码工作区」卡片一键点击 **`1. 安装依赖 (vp install)`** → **`2. 构建产物`** 或 **`构建并启动 / 重启`**。
3. 后续自行修改 Fork 源码后，直接点顶栏 **「重建并重启」** 即可秒级生效（或切至 `vp run dev` 热开发模式）。
