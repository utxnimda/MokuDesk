# MokuDesk 发布手册

本手册描述可重复执行的公开交付流程。实际发布版本、下载地址及校验结果统一记录在 [下载索引](downloads.md)。版本规则见 [版本维护](versioning.md)，包格式见 [模块包契约](module-packages.md)。

## 1. 公开范围以白名单为准

`config/distribution.json` 决定正式分发范围。当前 `bundledModules` 为空；`publicModules` 列出允许独立公开打包的正式模块。每次只发布实际更新并纳入当次范围的页签，严格检查实际文件与白名单一致。

| 内容 | Git 源码 | App Release | 独立页签 Release |
|---|---|---|---|
| 宿主、正式模块代码、锁文件、测试、文档 | 审阅后提交 | 由版本标签追溯 | 由模块标签追溯 |
| 宠物运行 WebM/PNG 与来源记录 | 审阅后提交 | 仅前端引用的运行媒体 | 不混入业务包 |
| 正式模块的前端、worker、运行资源 | 提交源文件 | 白名单中的 `.ndpkg` | 按模块 ID/版本发布 `.ndpkg` |
| 安装器、便携 ZIP、冻结程序、`.ndpkg` | 不写入 Git | 审核后的明确附件 | 审核后的明确附件 |
| 私有模块、外部导入包、本机运行数据、真实配置、凭据、fixture 二进制与原始视频 | 排除 | 排除 | 排除 |

## 2. 发布前检查与版本准备

```powershell
git status --short --branch
npm run check
npm run desktop:test
```

需要推进宿主版本时，编写发布草稿后运行：

```powershell
npm run version:prepare -- --file .local/next-release.json
npm run version:check
```

若需要发布模块更新，先在目标模块 `manifest.json` 提升版本号（绝不复用已有版本替换不同摘要）。审阅无误后提交干净源码。

## 3. 干净构建与隔离暂存

在 Windows PowerShell 中将临时目录隔离在工程 `.cache/tmp` 并清除外部 `CARGO_TARGET_DIR`：

```powershell
$env:TEMP = Join-Path (Get-Location) '.cache\tmp'
$env:TMP  = $env:TEMP
Remove-Item Env:\CARGO_TARGET_DIR -ErrorAction SilentlyContinue

npm run build
npm run build:module -- virtual-partner
npm run build:module -- companion-studio

npm run release:stage -- app
npm run release:stage -- module virtual-partner
npm run release:stage -- module companion-studio
```

暂存目录输出至：
- `dist/releases/app/<App版本>/`（`MokuDesk_<版本>_x64-setup.exe`、`MokuDesk_<版本>_windows-x64_portable.zip`、`app-manifest.json`、`release-manifest.json`、`SHA256SUMS.txt`）
- `dist/releases/modules/<模块ID>/<模块版本>/`（`<模块ID>-<版本>.ndpkg`、`manifest.json`、`release-manifest.json`、`SHA256SUMS.txt`）

<a id="registration-modes"></a>

### Windows 安装登记

当前用户版 NSIS 安装器在复制宿主前检查登记权限，复制后回读安装路径、名称、版本、发布者、主程序名和卸载命令。卸载器在删除登记后检查当前用户的目标卸载键。

**构建工具**　当前用户版使用仓库内的 [NSIS 模板](../apps/framework/desktop/src-tauri/installer.nsi)。Windows x64 构建机还需安装 Visual Studio 的 MSVC x86/x64 工具和 Windows SDK。[构建脚本](../scripts/build-installer-guard.mjs)通过 `vswhere` 查找工具，为 Unicode NSIS 生成与该包清单绑定的 x86 插件。安装目标仍为 x64。构建记录同时校验插件源码、[登记快照](../apps/framework/desktop/src-tauri/installer-registry.h)、[恢复日志](../apps/framework/desktop/src-tauri/installer-journal.h)、[临时文件回收](../apps/framework/desktop/src-tauri/installer-scratch.h)及其构建脚本。

**Windows 构建基线**　使用 `npm run build` 生成本轮构建 ID。打包时校验 Tauri 控制流、钩子和文件清单，在 `apps/framework/desktop/src-tauri/target/release/nsis/x64/installer-manifest.json` 保存清单及最终安装包摘要。生成便携目录后，`dist/app-build.json` v2 记录两种输出。发布暂存和 `npm run build:edition -- --skip-host` 遇到旧回执、构建来源、模板、文件或摘要不符时停止。请重新构建并检查差异，保留两份本机构建记录供核对，不将其加入公开附件。更换 Tauri 后先对照生成脚本审核控制流，再更新[基线和测试](../apps/framework/desktop/src-tauri/installer-manifest.mjs)。

**归属记录**　新安装器在卸载键中写入 `MokuReceipt` 和逐文件的 `MokuFile.N`。核对时使用同一代次、根目录身份、清单摘要和当前文件内容。缺失、待完成、过期或冲突的记录均不能证明归属。首装遇到同名文件即停止。升级要求原目录、原登记和已记录文件全部匹配，支持新增文件，不自动卸载旧版或迁移旧文件。旧版无完整回执、换目录、改名、移除旧条目都要先保留现场，不能直接覆盖。动态生成的卸载器按原记录核验。见[第 1 步](architecture-review-v1.8.0.md#install-step-1)及[第 2 步](architecture-review-v1.8.0.md#install-step-2)。

**操作范围**　限本地固定磁盘的普通目录，拒绝路径联接和多硬链接文件。卸载只移除确认归属的文件和快捷方式，保留目录、位置记忆、启动项及应用与插件数据。已取消递归清理数据选项。

<a id="quick-resume"></a>

**快速安装与重试**　[快速安装脚本](../scripts/quick-install.ps1)在调用安装器前由[投递程序](../scripts/quick_install.py)核对档位、构建回执、校验清单、安装包和整批插件的摘要与包内身份。安装器成功退出后还须核实维护锁、实际登记位置、主程序、各资源及卸载器。已安装同一构建且完整时可复用。投递目标遵循 `OPENDESK_DATA_DIR` 或当前用户漫游数据目录。遇到便携标记时按提示从应用内导入。

如宿主已经安装而插件投递或启动中断，保留同一工程的 `.venv`、`dist/app-build.json` 和原档位目录。在允许运行脚本的环境中，解决文件冲突后用原档位执行以下命令。

```powershell
.\scripts\quick-install.ps1 -Profile minimal -Resume
```

重试不联网、不重建、不重新安装。存在未完成日志时由原构建安装器以 `/RECOVER` 核实和恢复，再检查登记。若恢复后没有匹配的完整安装，则停止。投递先检查收件箱里所有同名文件，再暂存全部缺项并逐个发布。已发布且摘要相同的包复用，冲突时保留原件。查看 `[edition]`、`[host]`、`[packages]` 和 `[launch]` 输出判断失败阶段。启动请求成功后仍需在应用内确认导入和启用。

每次首装和升级都在卸载键写入并回读主程序的 `MokuHostIdentity`，记录卷序列号、128 位文件 ID 和创建时间。卸载器通过同一个独占句柄[核对身份](architecture-review-v1.8.0.md#uninstall-host-identity)、[校验完整内容](architecture-review-v1.8.0.md#uninstall-host-content)后把原件移入同卷备份，提交后才清除。主程序明确不存在时，仍须验证同一安装实例及其余所有资源才可清理。旧安装器生成的卸载程序不会自动获得此保护。

替换或删除已有主程序前，[占用检查](../apps/framework/desktop/src-tauri/installer-hooks.nsh#L216)会等待短暂的文件占用自行释放。每次复查使用独立的 Restart Manager 会话，无法创建会话或登记文件时，尝试以独占方式打开现有文件，随即关闭，不写入内容。安装器和卸载器均不要求系统强制关闭占用进程。静默卸载子进程核验原 `uninstall.exe` 时，短暂共享冲突会等待约 4 秒，其他资源约 1 秒。若返回 `85`，先查看出错的文件名和系统错误。`Win32 32` 表示共享冲突，待文件释放后再重试。文件身份或摘要不符时保留现场，不按名删除。更换 Tauri 或 NSIS 工具链后，需确认 `utils.nsh` 先于项目钩子载入，两个 Section 均在替换或删除主程序之前调用 `CheckIfAppIsRunning`。

卸载器只按已核验的句柄移走主程序，确认原路径空出后跳过模板中紧随其后的 `Delete`。打包时 `makensis` 会用 `PATH` 中的 Node.js 运行[模板检查](../apps/framework/desktop/src-tauri/check-uninstall.mjs)，并把打包输入 `MAINBINARYSRCPATH` 的 SHA-256 嵌入卸载器。请将该脚本、`installer-manifest.mjs` 和 `installer-hooks.nsh` 放在同一目录。若出现 `Unexpected Tauri Uninstall layout`，请核对生成的 `installer.nsi` 中 `Section Uninstall` 的检查宏、主程序删除和受控资源清理顺序，调整钩子后重跑 `--private-busy`、`--private-recreate`、`--private-replace` 和 `--private-rewrite`。安装和卸载时无需运行该检查脚本。

**失败恢复**　按[第 3 步](architecture-review-v1.8.0.md#install-step-3)在目标卷暂存新文件，核对原件后移入安装根下的 `.moku-backup-<唯一标识>`，快捷方式备份在链接同目录的 `.moku-link-<唯一标识>`。保留位置记忆、卸载项和原值类型的内存快照。提交前检测到失败会逆序撤回新增并还原原件及登记。完整回滚后，先消除占用、空间或权限等故障，再用可信安装包重试。卸载重试前要核验恢复出的原卸载器。提交后在完成页单独选择的桌面链接失败只记入安装详情。遇到进程中断，按[第 4 步](architecture-review-v1.8.0.md#install-step-4)处理。

**中断后只恢复**　先退出宿主并等相关任务结束。使用产生该操作的同一份可信安装包，在同一 Windows 账户下运行以下命令。将文件名替换为实际安装包文件名，勿直接执行来源不明的同名卸载器。

```powershell
$setup = (Resolve-Path -LiteralPath '.\MokuDesk_1.8.0_x64-setup.exe').Path
$process = Start-Process -FilePath $setup -ArgumentList '/S','/NS','/RECOVER' -Wait -PassThru -WindowStyle Hidden
$process.ExitCode
```

`/RECOVER` 只恢复，不继续安装。没有待处理记录时返回 `0`。提交前中断会撤销本次变更，提交后中断仅核验和清理。建议再次运行同一命令确认，再核对程序目录、快捷方式与卸载项。正常安装和卸载入口也会先检查未完成记录，恢复成功后继续本次请求。相同版本的重新打包文件可能属于另一构建，不能替代原包。

<a id="nsis-scratch"></a>

**强退和卸载后的临时文件**　安装、升级、卸载或执行上述 `/RECOVER` 时，安装器在持有维护锁后尝试回收上次加载的 `MokuGuard.dll`、`System.dll` 和卸载副本 `Un.exe`。若卸载后不再安装，可在卸载子进程退出后，用生成该卸载器的可信安装包执行上述命令。使用相同的 Windows 账户及原临时目录。原程序退出前，或文件仍被其他进程占用时，保留原件，释放后再次运行即可。

归属证据保存在维护目录的 `scratch-{GUID}.bin` 中，独立于事务日志。退出码 `0` 表示维护恢复成功，不能据此推断所有临时文件均已删除。当前进程的回执、无法核验的文件和空目录可以保留。不要手动改写回执、按名称清空 `ns*.tmp` 或 `~nsu*.tmp`，也不要直接运行临时目录中的 `Un.exe`。旧构建没有这些归属证据，不会被追溯接管。见[临时文件回收验收](architecture-review-v1.8.0.md#install-scratch)。

**同名文件的创建时间**　NTFS 可能在改名时沿用原路径的创建时间。升级时，安装器从已验证的原件句柄读取创建时间，在记录新暂存文件的身份前设置并回读该时间。新文件使用自身的文件 ID 和新包摘要。发布和恢复时仍核对完整身份及内容。

**锁和恢复记录**　当前用户的本地应用数据目录下有 `.moku-maintenance-MokuDesk\lock` 和操作期间的 `pending.bin`。已安装宿主运行时共享读锁，安装、升级、卸载及恢复需要独占。正常收尾后可以留下空的 `lock` 文件。发现未完成记录、锁文件非空或同名冲突时，保留两个文件及安装目录中的原件备份。请勿手动截断日志、删除锁文件或从其他用户复制记录。

| 退出码 | 含义与处理 |
|---|---|
| `73` | 无法确认登记权限，安装中止。核对当前用户的安装环境，或使用便携版 |
| `74` | 安装登记、文件身份、摘要或回执校验失败。检查首装是否仅撤回本次新增、升级是否还原旧版及其登记，保留目录中原有文件 |
| `76` | 卸载登记清理或回读失败，已触发回滚。核对原目录、卸载项及旧卸载器。静默卸载的父进程可能提前返回 `0`，不能据此判断子进程结果 |
| `77` | 等待约 4 秒后主程序仍被占用。让应用和相关任务正常退出后再试 |
| `78` | 无法确认主程序的文件访问状态。核对路径、错误码及当前账户的文件访问权限 |
| `79` | 卸载时移走主程序失败，或无法确认它已消失。卸载器在清理其他文件和卸载登记前中止。如果原路径已有同名新文件，先核对归属并保护该文件。确认仍为原程序时，解除占用或核对文件访问权限后再重试 |
| `82` | 主程序仍在，文件身份无法核实或与安装登记不匹配。卸载器保留文件、资源和卸载入口。先保护同名文件，确认归属后恢复原文件，或把无关文件移出安装目录再重试。复制相同内容不会恢复原文件 ID。不要手工伪造登记 |
| `83` | 文件身份匹配，但主程序内容与打包版本不符，或读取、计算摘要失败。卸载已中止并保留文件和卸载入口。先备份并核对变更，排查读取问题。确认原件可恢复时在原文件上恢复正确内容，或将需要保留的文件移出安装目录后再重试 |
| `84` | 无法确认当前安装实例、记录或目录。保留原安装和登记，核实是否为旧包、错误目录或其他安装实例。存在同产品和发布者的 WiX 登记时使用原 MSI 维护工具 |
| `85` | 文件冲突、被占用或路径无法安全解析。打开文件遇到共享冲突会短暂重试，每次都核验最终取得的句柄。先保护现有文件，再核对目录、链接、文件身份和内容 |
| `86` | 发布、移走资源或提交前创建快捷方式失败。核对原状后排除故障并重试 |
| `87` | 目标卷准备、可用空间或能力预检失败。确认可用空间和目录访问权限，选择支持文件身份和同卷改名的本地固定磁盘 |
| `88` | 登记快照、比对或回滚无法安全完成。停止启动，保留现场。核对安装详情中的冲突位置和备份，切勿运行同名替代品。将冲突文件单独保留，核对回执、文件 ID 与 SHA-256 后才可在同卷把备份原件移回空出的原路径，再用可信介质重试。无法核对或涉及登记冲突时请人工修复，勿直接清空备份或改写登记 |
| `89` | 目标状态已提交，备份清理未完成。核实当前版本或卸载结果，保留待核查的备份，不要将旧文件覆盖到已提交版本 |
| `90` | 宿主或其他维护操作正在占用锁。正常关闭宿主，等待已有操作结束后再试 |
| `91` | 无法安全核验或完成恢复。核实原安装包、Windows 账户、文件位置和权限。冲突时保留双方，单独移开已确认的新件后重试原包 `/RECOVER`。日志损坏或无法核实原件时保留现场，人工核查 |

[安装登记测试](../tests/desktop/nsis-registration.py)使用随机测试产品标识和当前构建的 NSIS 模板。权限预检失败时不会改用其他模式。`npm run check` 中的登记检查只运行[离线回归](../tests/desktop/test_nsis_registration.py)，单独执行可用 `npm run test:registration`，均不安装软件。

| 在[登记测试命令](architecture-review-v1.8.0.md#desktop-recheck)末尾选择一种模式 | 验收范围 |
|---|---|
| 不加参数 | 检查真实 HKCU 登记及清理，不判断系统界面是否可见 |
| `--verify-apps-list` | 在可登记的 Windows 交互终端运行。每次提示时刷新“设置 → 应用 → 已安装的应用”，搜索提示中的随机产品名。安装前、卸载后无匹配时输入 `absent`，首装和升级后输入唯一条目实际显示的版本。如果显示多个同名条目或无法确认，输入 `unknown` 使验收失败 |
| `--private-hive` | 使用独立的 Windows 注册表文件，验证原生读写、升级和清理，不证明用户列表可见 |
| `--private-busy` | 依次验证[检查通过后新出现的读锁](architecture-review-v1.8.0.md#uninstall-late-reader)返回 `79`、[持续占用](architecture-review-v1.8.0.md#uninstall-busy)返回 `77`，两次均保留主程序、卸载器和登记。最后等子进程确认短暂占用后释放文件，验证它能完成卸载。仅使用私有注册表 |
| `--private-recreate` | 在私有注册表包中，确认原主程序已移入备份后把一份已关闭的测试文件移到原路径。要求卸载后其文件标识和 SHA-256 不变、安装目录无其他文件、卸载项已清除且有成功回执。见[同名文件复测](architecture-review-v1.8.0.md#uninstall-recreated-file) |
| `--private-replace` | 使用私有注册表核对两版文件身份，验证检查后替换、卸载前换成等内容副本、身份登记缺失或损坏时均返回 `82`。恢复原件及登记后应能正常卸载。见[首次删除前的替换回归](architecture-review-v1.8.0.md#uninstall-host-identity) |
| `--private-rewrite` | 在独立的私有注册表包中，先后原地改写主程序中间和末尾的一个字节，保持文件身份、大小和修改时间不变。两次均应返回 `83`，恢复原始字节后正常卸载。见[原地改写复测](architecture-review-v1.8.0.md#uninstall-host-content) |
| `--private-faults` | 两个私有环境分别模拟首装发布者错误 `74` 和卸载登记残留 `76`。核对首装无残留、卸载恢复原文件及登记、故障撤销后原包或原卸载器重试成功 |
| `--expect-denied`、`--fixture-ini`、`--fixture-bad-version` | 分别验证真实拒写保护、文件模拟流程、模拟版本错误 |

[资源验收脚本](../tests/desktop/nsis-resource-safety.py)使用同样的 `--template`、`--previous`、`--previous-sha256`、`--current`、`--current-sha256` 输入。`--case matrix` 验证冲突与正常对照，`--case recreate` 依次检查 Worker、运行库、清单和卸载器的同名重建。同名重建时要求失败回执 `88`、保留重建文件和原件备份、恢复其他文件及登记。`--case profile` 验证重定向至测试目录的快捷方式及共享数据。这些用例都限定在随机测试目录和私有注册表内。

[回滚验收脚本](../tests/desktop/nsis-rollback.py)沿用上述五个输入，只运行私有注册表和模拟用户目录。默认执行故障及恢复矩阵。另加 `--wizard` 时在目录页回调模拟取消，再用不带 `/S` 的 `/P /NS /UPDATE` 升级。`--wix-only`、`--unregister-only` 和 `--cleanup-only` 可分别验证同名 WiX 登记、卸载登记移除后故障和提交后备份清理冲突。仅隔离验收允许用环境变量 `MOKU_TEST_FAST_NSIS=1` 将测试包压缩改为 zlib。生产包保持原有压缩配置。

[中断与并发验收](../tests/desktop/nsis-interruption.py)也使用上述五个输入。在随机私有注册表和测试目录内验证中断、二次恢复、日志损坏及并发拒绝。仅私有包编入进程退出探针，`92` 是测试包中断标记。`--tail-only` 可单独验证完整提交记录丢失。物理断电和整机重启不属于本轮实测。

[临时文件回收验收](../tests/desktop/nsis-scratch.py)使用同一组五个输入和私有注册表，验证强退及普通卸载后的回收、占用重试、同名替换与回执冲突。测试只观察本次隔离目录，不代替产品回收目标。

[性能验收](../tests/desktop/nsis_performance.py)复用同一组输入和私有注册表。使用 Windows 工程 Python，保持断言开启，不设置 `MOKU_TEST_FAST_NSIS`。默认 `--rounds 4 --hold-ms 350` 包含一轮不主动预热、三轮预读及单独一轮短暂占用。在 `.cache/MokuTest…/observations/performance.json` 核对每次的文件量、计时、进程读写量和逻辑空间抽样。最后一个卸载周期结束后另执行一次不计时的恢复并检查临时文件。脚本不清系统缓存。口径和本次数据见[第 5 步](architecture-review-v1.8.0.md#install-step-5)。

验证升级时应提供版本递增、主程序摘要不同的两个包。普通卸载要同时收到当前测试版本的成功回执、确认主程序和卸载器消失，并验证卸载项消失。回执仅由测试包生成。确认卸载项已消失并核实专属键后，脚本单独清理普通卸载保留的位置记忆。失败时保留首个错误并附加收尾异常。详见[验证记录](architecture-review-v1.8.0.md#registration-followup)。

## 4. 推送源码、注解标签与 GitHub Release

```powershell
$releaseRepo = 'utxnimda/MokuDesk'
$appTag = 'v1.0.0'
$moduleTag = 'modules/virtual-partner/v1.7.6'

git tag -a $appTag $releaseCommit -m 'MokuDesk 1.0.0'
git tag -a $moduleTag $moduleCommit -m 'virtual-partner 1.7.6'
git push --atomic origin main "refs/tags/$appTag" "refs/tags/$moduleTag"
```

使用 UTF-8 `--notes-file` 创建 Release（模块设 `--latest=false`，App 设 `--latest=true`，加 `--verify-tag`）：

```powershell
gh release create $moduleTag @moduleFiles --repo $releaseRepo --verify-tag --title '虚拟伙伴 1.7.6' --notes-file .local/release-virtual-partner.md --latest=false
gh release create $appTag @appFiles --repo $releaseRepo --verify-tag --title 'MokuDesk 1.0.0' --notes-file .local/release-app.md --latest=true
```

## 5. 远端回下核验与更新索引

发布后将全部远端附件下载到全新本地临时目录，逐一核对字节大小与 SHA-256 与暂存清单一致，再更新 `docs/downloads.md` 并单独提交推送（不移动已发布标签）。
