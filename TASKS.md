# Midway Advisor 开发交接 · v0.9-dev

## 审查结论

### 7.42a 配方档案与实战商店回放

- T18 已收录 132 条有来源的合成路线，覆盖当前种子目录的 50 件可合成装备。Windows 启动脚本默认载入独立档案。预算按货位实价计算，缺配件时不生成卷轴购买方案。
- T30–T32 完成 8 张真实商店截图回放。修复 R4、R9 已打开货架时被判为备战的问题。魔鬼意志和骑士剑均进入首选计划，后续画面可见成品。缺少完整候选、实际动作与比赛结果，正式行动一致率与胜率评估仍无可纳入样本。详见 [截图评估](真实商店截图推荐评估.md)。
- 本轮自动回归 225 项通过、1 项真实 Win32 热键跳过。使用新档案的 62 条英雄路线回放全部通过。Edge 离线控制台冒烟通过，并实测 R9 未确认商店时隐藏预算、确认商店后显示骑士剑预算、切到战斗后撤下预算。

### v0.9-dev 离线功能与实际运行复验

依用户要求，先完成现有离线功能及软件测试；真实迷乱奇境模板和实战准确率留待用户提供图像后验证。

| 任务 | 本轮实施结果 |
|---|---|
| T10–T15 | 本机 Windows WinRT OCR、显式布局/区域配置、锚点定位货位及名称/数值核对接通。桌面有一键合成示例、当前画面核对、人工补全后生成建议、推进帧自动撤下旧卡片，并采用单个 OCR 后台任务、无积压队列。真实游戏模板尚未提供。 |
| T18 | 新增带补丁和来源的人工核实配方导入、显式覆盖与别名冲突校验、覆盖报告及每局固定配方档案 ID。内置 5 条历史路线尚未独立核实；51 个装备名称中 49 个暂无已知配方，不由普通 Dota 配方猜测。 |
| T29 | 增加离线站点英雄目录候选核对，输出新链接待映射清单；不自动写入英雄映射。 |
| T30–T32 | 授权记录时保存本局统计快照档案，离线生成规则/两站/历史三组预测；按日期、补丁和整局隔离，统计证据不足时拒绝提升。实际历史数据仍待采集。 |
| T33–T34 | 实际启动主程序并操作一键 OCR 示例、独立 Chrome 测试、Qt 原生焦点/穿透、WGC 捕获与退出、60 秒持续回归。 |
| T35–T37 | 新增离线诊断、优先使用本项目虚拟环境的启动入口、临时 OCR 图片及合成示例退出清理。保持原要求的暂缓打包和发布；正式两小时、跨物理屏、Win10 与实际游戏验收待进行。 |

**实机证据：** 真实 OCR 从合成商店读取 R6、5 难度、1900 金、2 空格、Ballista、1800 金共 6 项，首帧待核对，第二帧全部确认。实际 Qt 对话框手工补 `sniper` 后生成剩余 100 金建议，继续播放第 3 帧撤下旧卡片。启动日志 `Midway Advisor desktop ready`，退出返回码为 0。示例证据在上级 `demo/ocr-reviewed-window.png`、`demo/ocr-reviewed-advice.png`。

最终自动化回归 `python -B -m unittest -q` 共 222 项，221 通过、1 项 Win32 热键环境性跳过。真实 Chromium 1/1、真实 Qt 6/6、OCR 桌面核对 1/1、三屏模拟 2/2、双路线回放 62/62。`doctor.py --desktop --ocr` 返回 `ready: true`，`pip check` 无冲突。合成场景对 12 次实际 WinRT OCR 采样，单帧中位数 452.6 ms、P95 475.3 ms（12 次小样本，P95 为最大值），包含区域处理及 PowerShell OCR 过程，不含双帧等待、真实游戏采集或渲染。因此完整实时建议 P95 ≤500 ms 的目标尚未验收。

首轮 WGC 测试的前台焦点用例因目标没有成为前台超时，随后单独实机复验通过，最终完整 WGC 冒烟 6/6 通过（耐久另行执行）：20 次切换命令到隐藏 P95 63 ms，12 次重复停止的主进程句柄均为 842。普通窗口捕获、同标题目标切换、最大化、黑帧、捕获排除、停止与退出均通过。60.2 秒耐久 152 次画面与决策更新，目标变色至预览 P95 125.0 ms；父进程句柄 824→823、峰值 827，工作集 164.9→165.2 MiB、峰值 165.7 MiB，提交内存 98.3→99.5 MiB、峰值 99.6 MiB。该结果只覆盖一台 Windows 目标机的普通测试窗口。正式 7200 秒验收入口见 README，尚未执行。真实 Chrome 测试已通过，取代前轮沙箱无法启动的情况。

### 新版引擎集成与后续阶段增量

以下为当前工作区新增实现及验收边界，原有表格与后续记录保留前几轮开发的历史证据。

| 任务 | 当前状态 |
|---|---|
| T16–T21 | 手动控制台与 `/plan` 会话入口已接入事件状态、预算、配方、孔位及净化。稳定装备实例 ID、寄存待核对、旧货架拒绝、撤销与本局回放已通过集成测试。SQLite 依然是独立可选存储模块，本局事件默认仅保留内存。 |
| T22–T27 | 已接入新版全英雄路线、队伍评估、完整商店缺货计数、路线锁定、NPC 观察和终局矩阵。网页显示结构化建议，联动面板和 Qt 覆盖层采用新版首选及战斗隐藏状态。62 条历史模拟路线已覆盖，实际游戏尚待验证。 |
| T10–T11 | 增加离线实际像素模板匹配、两独立锚点、布局唯一性和动态货位区域证据合同。无真实模板和自动货位检测器，真实画面仍待采集标注。 |
| T12–T15 | 增加结构化识别证据校验、OCR/图标冲突拒识、双帧确认；单张截图只供核对、遮挡撤回、未知场景隐藏。离线指标支持精确率、召回率、拒识和 P95，缺少实际英雄/商品/金币 OCR 与独立测试集。 |
| T29 | 数据校验、来源故障定位、日期倒退拒绝及当前/备份缓存回退强化完成，已通过站点夹具回归。缺少独立英雄目录来源，新英雄自动发现与待映射清单仍需可靠输入。 |
| T30 | 控制台提供明确授权后保存完整行动前候选、实例、费用与实际动作，局后手工关联比赛 ID 和结果。独立本地 JSON 原子写入，跨服务进程加锁，默认无记录、无自动上传。 |
| T31 | 离线比赛元数据核对，明确人工验证模式、槽位、英雄映射、补丁和行动前状态，报告命中和排除原因。尚无实际研究对局验证。 |
| T32 | 已建立按日期与整局隔离的对照评估入口，接受独立策略预测并统计覆盖率、人工选择一致率。三组策略完整实测数据和排序效果尚待验证。 |
| T33–T37 | 旧版普通窗口与 WGC 冒烟证据继续有效，本轮增加新版 HTTP、Qt 离屏和短时决策性能检查。真实 Windows 多屏、游戏场景、2 小时耐久、发布与安装包验收待后续。PyInstaller 打包仍按先前用户要求暂缓。 |

新增操作与命令在 README 中维护。测试证据详见下方本轮集成记录。

根目录是方案、另一套数据与脚本以及 MidwayAdvisor 源码目录。初始审查时两级目录都没有 Git 元数据，现已在上级目录建立本地 main 分支，基线 a53fcf1。根目录 midway_advisor_data.json 的英雄键形如 bex_and_bogg，另含 antiques_global 和 random_events。应用使用 heroes.json 和 seed.json，键形如 bex。两份数据不宜直接替换。本轮未改动外层数据、同步脚本和原方案。

| 任务 | 进度 | 证据与限制 |
|---|---|---|
| T01 | 已完成 | 修改前在 Python 3.11 运行原测试 6/6 通过。上级目录 MidwayAdvisor-v0.4-baseline.zip 已设只读，10 个文件逐字节核对。当前工程为开发副本 |
| T02 | 手动输入已接通 | midway/domain.py、compat.py、engine.py 保留旧字典接口，增加货位、背包实例和结构化建议。仅按本次输入行号分配 ID，跨帧追踪、完整配方和实体别名仍待实现。排序规则仍只判断是否持有 |
| T03 | 已接通 | midway/service.py、app.py、index.html、panel.html 实现每局固定快照、版本检查、条件变量长轮询和手动暂停。旧版无 run_id 的 /plan 仍无状态 |
| T04 | 普通窗口已验证 | desktop.py、midway/ui/overlay.py、app.py、index.html。桌面窗口通过随机配对值接收网页对局，Qt 主线程显示透明卡片 |
| T05 | 已实现，单屏实测和三屏模拟通过 | 外部窗口选择、客户区移动缩放、失焦和最小化收起、恢复和关闭解绑。混合 DPI 跨物理屏仍需复验 |
| T06 | 离线基础完成 | midway/capture/offline.py、tests/replays/manual.json。支持截图和无声录屏播放，示例事件单独回放。尚未做媒体时间戳与标注同步、OCR |
| T07 | 普通窗口 WGC 冒烟通过 | 仅捕获选定窗口，客户区实时预览，黑帧拒绝，手动保存 PNG，停用后退出捕获进程 |
| T08 | 热键、配置与托盘已完成（打包延后） | midway/ui/settings.py、hotkey.py、tray.py、desktop.py。支持默认 `Ctrl+Alt+H` 全局热键、改键与原子持久化、冲突优雅降级、系统托盘与干净退出；按用户要求暂不做 PyInstaller 打包 |
| T09 | 基础完成 | midway/vision/manifest.py、tests/fixtures/sample_manifest.json、sample_annotations.jsonl、test_vision_manifest.py。样本清单、JSONL 标注模式、脱敏/授权核查、按局/哈希防泄漏划分与 CLI 校验已落地；仍待真实多分辨率样本采集 |
| T16 | 已完成（仅模拟/单测验证） | midway/domain.py、midway/state/{events,reducer,replay,store}.py、test_v07_state.py。事件去重 `(run_id, dedup_key)`、延迟帧与旧 `shop_revision` 丢弃、人工纠正、回滚/撤销、重开隔离及可选 SQLite 单事务持久化 |
| T17 | 已完成（仅模拟/单测验证） | midway/state/reducer.py、test_v07_state.py。分离看见、推荐、购买、装备、寄存与归还；`OfferDisappeared`/`AdviceShown` 绝不扣款或入包；同名货位与钉住刷新保留、R8 寄存跨 R9 至 R10 待核对归还 |
| T18 | 已完成（仅模拟/单测验证） | midway/engine/recipes.py、test_v07_recipes_sockets.py。带数量配方 DAG、多条替代路线、零价与未知价卷轴区分、重复组件、精确环路径检测及共享组件单次消耗（过滤寄存中实例） |
| T19 | 已完成（仅模拟/单测验证） | midway/engine/sockets.py、test_v07_recipes_sockets.py。孔位/稀有度/技能目标/邪异负面与净化状态、拆解销毁与可回收词条分析、R11–R13 超绝蛙留孔规则及 R13 折扣补命与双诅咒分项处理 |
| T20 | 已完成（仅模拟/单测验证） | midway/engine/budget.py、test_v07_budget.py。枚举跳过、预留/买命/净化、单买、双买、合成、钉住与刷新；逐步模拟余额、空位与共享组件限制，随机结果前终止（`stops_before_rng=True`） |
| T21 | 已完成（仅模拟/单测验证） | midway/engine/budget.py、test_v07_budget.py。输出首选/次选/备选、理由、短缺金额、阻塞原因与重算条件；已折扣价格禁止再折，未知金币/必留费用/货位价停发具体金额建议 |
| T22 | 已完成（仅模拟/单测验证） | midway/engine/build.py、test_v08_builds.py。31 位英雄多定位模板（承伤/清杂/单体/回复救援）、主备路线、纪念品前置、关键组件/替代件、转型条件、双站证据来源与低样本/补丁/缺配方透明降级说明 |
| T23 | 已完成（仅模拟/单测验证） | midway/engine/build.py、test_v08_builds.py。四维定位队伍覆盖评估；队友未知/未填满仅提示分工、不假定缺光环；仅已确认 `allied_auras` 扣减重复光环价值 |
| T24 | 已完成（仅模拟/单测验证） | midway/engine/build.py、test_v08_builds.py。开局纪念品确认后调整技能与终装；1 次商店未见主件保持主线，连续 2 次不同商店未见触发备选路线；`route_locked=True` 绝不自动切换 |
| T25 | 已完成（仅模拟/单测验证） | midway/engine/npc.py、test_v08_npc_endgame.py。18 个 NPC 完整模板与四态（`present`/`absent`/`completed`/`insufficient_info`）共 72 项核验，覆盖老滑头 R8→R10 跨 R9 警示、超绝蛙空孔、拉比克卷轴≠书、波戈邪异优先与福尔图娜门槛 |
| T26 | 已完成（仅模拟/单测验证） | midway/engine/endgame.py、test_v08_npc_endgame.py。难 6+ 隐藏线四状态（`intent`/`has_book`/`book_delivered`/`teleported_hidden`）与 `delivery_failed` 回退常规 R14–R15、R16 独立分支标号、战斗收起覆盖层与 R4 关闭商店卡 |
| T27 | 已完成（仅模拟/单测验证） | midway/engine/{__init__,replay_v08}.py、test_v08_replay.py。31 英雄 × 2 路线 = 62 条主线与偏离路线端到端回放全通过，显式暴露缺配方/低样本/补丁冲突缺口，禁用无依据精确伤害百分比并提供 `--summary` CLI |
| T28 | 已完成 | midway/data/ 独立站点适配器与 provenance 元数据、页面改版夹具回归测试、`cache.prev.json` 自动回滚及 `seed.json` 脏词条清理已完成；`sync_data.py` 保留兼容门面 |

## 数据与复验

内置快照 31 位英雄。按英雄累加 MS 终装 310、强化 310、开局纪念品 248、技能位置 474，DCP 后期物品 248。原测试遍历 31 × 17 个组合，仅验证规则输出。

在本目录运行 python3.11 -B -m unittest test_run -v 和 python3.11 -B -m unittest -v。新增 test_run.py 6 组通过，合计 12 组通过。延迟计算用线程事件强制旧请求后完成。快照切换用内存副本模拟。

离线 Chromium 双窗口样本 M01 见上级 demo/Midway-0.5-dev.mp4。狙击手 R0 → R6 金币空白 → 1900 金 → 双货位弩炮 → 未知和无效报价 → R13 缺命预留 800 金，弩炮 1800 金还差 700 金 → 手动暂停 → 重置。录像由两个测试窗口并排合成。自动化使用无头浏览器，未测系统前台窗口、真实对局、联网更新、识别和长时性能。

回退时将只读基线解压至独立目录并从该目录启动，保留当前开发目录和本地数据。

## 本轮 v0.8-dev 集成复验

本轮以 `MidwayAdvisor` 的实际 HTTP 会话及覆盖层消费链路为入口，保留现有未提交修改。使用仓库 `.venv`，默认编码环境下修复回放 CLI 的 JSON 输出兼容性。

| 范围 | 结果 |
|---|---|
| `python -B -m unittest -q` | 209 项，208 通过，1 项真实 Win32 热键按环境跳过 |
| 本机 HTTP 正常入口 | 新版预算和构筑、人工修订、撤销实例 ID、事件审计、研究记录授权/关联测试通过 |
| 31 英雄 × 17 回合 `Run.submit` 遍历 | 527/527 通过，单轮 Python 决策 P95 约 6.65 ms（不含捕获、OCR、浏览器与绘制） |
| 全英雄双路线回放 | 62/62 通过，31 英雄仍缺配方，10 英雄有低样本说明 |
| `display_checks` | 独立进程 2/2 通过 |
| `desktop_checks` | 独立进程 5 通过、1 项原生交互桌面测试跳过 |
| `capture_checks.ImageTests` | 1/1 通过 |
| 网页脚本语法、依赖 | `node --check` 检查控制台及面板通过；`pip check` 无冲突 |
| `browser_checks` | Chromium 沙箱内 crash server 启动失败；自动审批因用量限制未执行。真实浏览器 DOM 流程脚本已提供，未取得实机通过证据 |

本轮新增的离线视觉模板使用合成图形测试，识别统计不计入实际游戏准确率。比赛核对和策略评估仅使用夹具；真实数据、独立策略预测、物理显示器和连续运行验收均待补。尚未完成 v1.0 发布条件。


## T04、T06 复验

在 MidwayAdvisor 目录运行以下命令。原有 12 项和桌面 5 项均通过。原生测试窗口若在后台，请在 90 秒内点击其标题栏激活。

~~~powershell
python3.11 -B -m unittest -v
$env:MIDWAY_NATIVE='1'
..\.venv\Scripts\python.exe -B -m unittest desktop_checks -v
~~~

桌面环境由 requirements-desktop.txt 和回放与覆盖层.bat 管理。desktop_checks.py 覆盖 M02 固定事件两次重放、截图自然排序、视频解码和结束状态、控制台配对及 Windows 命中测试。另用原 M01 录像验证 1512 × 980 的 249 帧均可解码，实际在卡片中点击和拖动，底层收到按下和释放，右方向键推进至 R6。原 M01 录像仅展示网页版本。未测试实际游戏、长时性能或多屏环境。

回退到本次开发前可在仓库根目录执行 git worktree add --detach ../MidwayAdvisor-baseline a53fcf1，在独立目录使用原网页版本。

## T05、T07 复验

实现基线为 2dc3769。Windows 11 版本号 10.0.26300，Python 3.11，PySide6 Essentials 6.12.1。一台物理显示器，3840 × 2160、125% 缩放。其余显示器由 Qt 离屏平台模拟，不会改变系统显示设置。

- 桌面接入点为 desktop.py、midway/ui/external.py 和 midway/ui/overlay.py。窗口标题仅用于界面选择，绑定后核对 HWND、进程、线程和窗口类。midway/capture/windows.py 与 geometry.py 在物理像素空间求可见区域，再按各屏原点和比例映射到 Qt 坐标。
- midway/capture/wgc.py 使用独立进程托管每次 WGC 会话。主程序只保留最新可用帧。测试发现同一进程内反复新建会话后会残留句柄，已用进程退出回收。静态窗口缩放后，如果新帧池暂时收不到重绘，按该尺寸重启一次会话。尺寸不匹配时不输出截图。
- requirements-desktop.txt 新增 Windows 专用 PyWinRT 依赖。网页版仍可只用标准库。原有回放不依赖 WGC 能力检查。

在 MidwayAdvisor 目录运行下列命令。每个 Qt 测试模块使用独立 Python 进程。请保留交互式桌面，若测试窗口未自动置前，点击「Midway WGC test target」或带「点击激活」的窗口标题栏即可。WGC 测试只对自己创建的独立测试进程进行捕获。

~~~powershell
python3.11 -B -m unittest -v
..\.venv\Scripts\python.exe -B -m unittest display_checks -v
$env:MIDWAY_NATIVE='1'
..\.venv\Scripts\python.exe -B -m unittest desktop_checks -v
..\.venv\Scripts\python.exe -B -m unittest capture_checks -v
..\.venv\Scripts\python.exe -m pip check
~~~

| 范围 | 本次结果 |
|---|---|
| 原规则、会话和 test_geometry.py | 16/16。含负坐标、屏幕边界、移除屏幕后的重定位、空间不足、尺寸不匹配 |
| display_checks.py 和 tests/displays.json | 2/2。三个模拟屏分别为 125%、150%、100%。反复移动 Qt 卡片，检查屏幕、位置、宽度、文本和不可见状态 |
| desktop_checks.py | 5/5。含原生焦点、穿透、移动、手动控制台、截图与视频回放 |
| capture_checks.py | 6/6。实测普通窗口和无边框窗口、同名切换、最大化、最小化、恢复、目标关闭、黑帧拒绝与恢复、PNG 回读、暂停和预算变化。权限拒绝分支由模拟异常覆盖 |
| T05 失焦 | 最终一轮 20 次切换，从向测试进程发出切窗指令至 Qt 卡片不可见，P95 为 47 ms。非显示器光学测量 |
| T07 截图与释放 | 目标变色后比对卡片后方整块图像，未混入覆盖层。12 次停止后主进程句柄数均为 787，无存活的捕获子进程。依赖检查通过 |

另用本地动态校验图运行两段各 7 秒的短测。首次启动至首帧约 703 ms。从工作进程开始读回 WGC 帧到界面收到预览，1280 × 720 共 90 帧，P95 为 63 ms。3840 × 2071 共 63 帧，P95 为 94 ms。未计源窗口绘制、OCR 或推荐耗时。校验图的两份本地结果位于上级 demo/WGC-client.png 和 demo/WGC-preview.png，未纳入版本控制。

未覆盖多台物理显示器之间的实际拖动、独占全屏、真实游戏、HDR 色彩准确性和两小时耐久测试。后续先在允许捕获的普通窗口上补混合 DPI 实机验收。若需回退，可在仓库根目录运行 git worktree add --detach ../MidwayAdvisor-before-WGC 2dc3769，在独立目录使用旧版本。

## T08 复验（全局快捷键、本地配置与系统托盘；暂不打包）

- `midway/ui/settings.py`：`DEFAULT_HOTKEY = "Ctrl+Alt+H"`、`parse_hotkey()`（规范修饰键顺序 `Ctrl`/`Alt`/`Shift`/`Win`，支持字母、数字、`F1`–`F12` 及常用导航键，拒绝空值或无修饰键单键）、`default_settings_path()`（支持 `MIDWAY_CONFIG_PATH` 覆盖，Windows 默认 `%APPDATA%\MidwayAdvisor\settings.json`）、`load_settings()`（缺失/损坏/非法配置安全回退默认）及 `save_settings()`（同目录临时文件 + `os.replace` 原子写入）。
- `midway/ui/hotkey.py`：`Win32HotkeyBackend`（`ctypes.WinDLL("user32", use_last_error=True)`，声明 `argtypes`/`restype`，带 `MOD_NOREPEAT`）与 `GlobalHotkey`（安装 `QAbstractNativeEventFilter` 安全处理 PySide6 `VoidPtr` 与 `WM_HOTKEY`，改键失败保留旧热键，冲突 1409 返回中文提示，退出时幂等注销）。
- `midway/ui/tray.py` 与 `desktop.py`：程序化 64×64 托盘图标 `make_tray_icon()`（无外部二进制资源）、`HotkeyDialog`（`QKeySequenceEdit` 实时校验、支持 `Win`/`PageUp`/`PageDown`/`Insert`/`Delete` 回读映射及一键恢复默认）、`TrayController`（离屏/无托盘环境优雅降级、主窗显隐、建议双向防循环同步、热键状态提示与退出）并接入 `Preview`；保留 `Preview("")`、`closeEvent` 即时清理及窗口内 `H` 键兼容。打包（PyInstaller 等）按要求暂不实施。

在 MidwayAdvisor 目录运行以下命令（PowerShell 5.1；测试本地 HTTP 时清空代理环境变量）：

~~~powershell
$env:http_proxy=''; $env:https_proxy=''; $env:NO_PROXY='127.0.0.1,localhost'
..\.venv\Scripts\python.exe -B -m unittest -v
..\.venv\Scripts\python.exe -B -m unittest display_checks -v
$env:QT_QPA_PLATFORM='offscreen'; ..\.venv\Scripts\python.exe -B -m unittest desktop_checks -v
..\.venv\Scripts\python.exe -B -m unittest capture_checks.ImageTests -v
..\.venv\Scripts\python.exe -m pip check
~~~

| 范围 | 本次结果 |
|---|---|
| `unittest -v`（含 `test_all`、`test_run`、`test_geometry`、`test_settings_hotkey`、`test_tray`） | 41 项（离屏/沙箱下 40 通过、1 项真实 Win32 冒烟按环境跳过；实机交互桌面下 Win32 注册/冲突/注销冒烟通过） |
| `desktop_checks.py`（offscreen） | 5 项（4 通过、1 项 `MIDWAY_NATIVE` 跳过） |
| `display_checks.py` | 2/2 通过 |
| `capture_checks.ImageTests` | 1/1 通过 |
| `pip check` | 依赖无冲突，未新增打包依赖或打包脚本 |

## v0.5 缺陷修复、T09 基础与 T28 复验

### 1. 已审计 v0.5 源码缺陷修复
- `engine.py`：移除将 `slots=None` 静默改写为 `0` 的逻辑，改为严格校验非负整数；R11–R13 未持超绝蛙时区分未填写空孔、有兼容空孔与无空孔三种提示。商店候选按分级键稳定排序（可买 `0` > 留钱/确认预算/确认价格 `1` > 待核对 `2` > 暂缓 `3`），避免双方买不起时已持有装备反超未持有目标装。
- `midway/compat.py`：`first_advice()` 新增 R1 难 6+ 隐藏线未拿书时的拉比克的书预留建议（区分缺预算、金额不足、余额足够），同时保持 R13 补命逻辑不变。
- `midway/ui/external.py`：捕获失败后显示「切回手动」按钮并记录失败时的 `(run_id, revision)`；点击「切回手动」/「测试卡」或手动控制台提交新修订后自动恢复手动覆盖层，兼容原有 `capture_checks.py::test_denied_and_rebind`。
- `midway/ui/overlay.py`：`lines()` 在 `target_id` 缺失于 `choices` 时安全回退不再抛出 `StopIteration`；`present()` 仅在目标坐标变化时调用 `move()`。
- `midway/capture/wgc.py`：`_Session._stream` 在创建帧池前过滤零尺寸过渡帧，`Capture._capture` 为 `recv_bytes()` 补齐 `EOFError` 捕获，`_run_session` 错误回传防御管道断开异常。
- `app.py`：按 media type 解析 `Content-Type`（兼容 `application/json; charset=utf-8`），并校验请求体必须为 JSON 对象。
- `desktop.py`：`Preview.refresh()` 检测手动对局关闭状态，切换为「手动控制台 · 已断开」及明确的恢复/回放提示。
- `启动.bat`、`离线启动.bat`：统一 Python 3.11+ 查找与 `-B app.py` 启动参数，非零退出时 `if errorlevel 1 pause` 保留报错现场。
- `test_all.py`、`test_run.py`、`desktop_checks.py`：本机 `127.0.0.1` HTTP 测试改用 `ProxyHandler({})` 绕过代理干扰，并补齐全部回归用例。

### 2. T09 视觉样本清单与 JSONL 标注基础
- `midway/vision/manifest.py`、`midway/vision/__init__.py`（纯标准库，PEP 562 延迟导出避免 `python -m` 重复导入警告）：实现 `BBox`、`ManifestEntry`、`AnnotationRecord` 严格校验（保留 `None` vs `0` 语义、拒绝路径穿越与非递增帧号）、原子读写、`validate_dataset`（脱敏与授权核查、缺失/重复帧与 `run_id`/`source_hash` 跨集泄漏检测）、Union-Find 确定性按局划分 `split_by_run`、覆盖率统计及 `--check` 校验 CLI。
- 新增合成夹具 `tests/fixtures/sample_manifest.json`（3 局 5 片段，覆盖 `zh-CN`/`en-US`、`1080p`/`1440p`、1.0/1.25/1.5 DPI 及 `hero`/`shop`/`combat`/`unknown`）、`tests/fixtures/sample_annotations.jsonl` 及 `test_vision_manifest.py`（24 项）。

### 3. T28 数据适配器分离、来源元数据与回滚
- `midway/data/providers/`（`base.py`、`midwaystats.py` `ms-v2`、`dotacounterpick.py` `dp-v2`）与 `midway/data/catalog.py`（纯标准库）：拆分两站解析器并记录 `ProviderMeta`（`source`、`parser_version`、`sample_definition`、`page_date`、可选 `patch`）；使用区域无关的英文月份解析、`Visible` 防御孤立闭合标签、限制同源抓取并禁止 HTTPS→HTTP 降级；`cache.json` 发布前对旧有效缓存做原子备份 `cache.prev.json`，损坏时按 `cache.json` → `cache.prev.json` → `seed.json` 自动回退。
- `sync_data.py` 保留完整兼容导出；`history.py` 补齐 `flush`/`fsync` 与临时文件清理；清理 `seed.json` 中 `bex` 的 `C Curse Whistle` 与 `invoker` 的 `:\N` 异常词条（保留 `X Marks the Spot`）；新增 `tests/fixtures/html/` 改版回归夹具与 `test_data_adapters.py`。

### 本轮综合复验
在 MidwayAdvisor 目录运行（PowerShell 5.1；无需手动清空代理变量）：

~~~powershell
..\.venv\Scripts\python.exe -B -m unittest -v
..\.venv\Scripts\python.exe -B -m unittest display_checks -v
$env:QT_QPA_PLATFORM='offscreen'; ..\.venv\Scripts\python.exe -B -m unittest desktop_checks -v
..\.venv\Scripts\python.exe -B -m unittest capture_checks.ImageTests -v
..\.venv\Scripts\python.exe -m midway.vision.manifest --manifest tests/fixtures/sample_manifest.json --annotations tests/fixtures/sample_annotations.jsonl --check
..\.venv\Scripts\python.exe -m pip check
~~~

| 范围 | 本次结果 |
|---|---|
| `unittest -v`（含 `test_all`、`test_run`、`test_geometry`、`test_settings_hotkey`、`test_tray`、`test_vision_manifest`、`test_data_adapters`） | 84 项（83 通过、1 项离屏/沙箱下真实 Win32 热键冒烟跳过） |
| `display_checks.py` | 2/2 通过 |
| `desktop_checks.py`（offscreen） | 6 项（5 通过、1 项 `MIDWAY_NATIVE` 跳过） |
| `capture_checks.ImageTests` | 1/1 通过 |
| `midway.vision.manifest --check` | 退出码 0（`valid: true`，3 局 / 5 片段 / 6 帧） |
| `pip check` 与标准库隔离 | 无依赖冲突；网页、数据适配器与视觉清单模块均为纯标准库，未新增打包依赖 |

## v0.7（T16–T21）复验（状态机、配方图、孔位规则与多步预算）

本轮全部 v0.7 模块均为纯 Python 标准库实现（未新增第三方依赖或打包脚本），当前状态为**已实现、仅模拟与单元测试验证**（真实游戏视觉接入与长时运行待后续阶段验证）。

- **T16–T17 对局状态与事件溯源**（`midway/domain.py`、`midway/state/{__init__,events,reducer,replay,store}.py`、`test_v07_state.py`）：保持 `Offer`/`ItemInstance`/`RunState`/`Advice` 位置参数 100% 向后兼容并追加可选字段及 `PendingCheck`/`Observation`；实现 19 类冻结事件、`RunReducer`/`RunSession` 去重 `(run_id, dedup_key)`、跨局隔离、旧帧/旧 `shop_revision` 丢弃、悬停→锁定清空旧构筑、重开清状态保配置、`OfferDisappeared`/`AdviceShown` 零扣款、`ItemBought` 证据核验与 UID 去重、同名货位独立钉住并跨刷新保留、R8 寄存跨 R9→R10 `verify_stash_return`（`active_inventory` 排除 `location=="stash"`）、`undo()`/`rollback_to()`、`replay_events` 审计指标，以及默认不自动创建的可选 SQLite `StateStore`（11 张表、单事务提交事件与库存、备份迁移与事件回放恢复）。
- **T18–T19 配方 DAG 与孔位/拆解/诅咒规则**（`midway/engine/{__init__,recipes,sockets}.py`、`test_v07_recipes_sockets.py`）：实现 `RecipeGraph`（自环/2 节点/3 节点精确环路径检测与回滚、多路线择优、重复组件数量、`price==0` 零价卷轴 vs `price is None` 未知价卷轴 vs 缺卷轴缺口、`evaluate_joint_crafts` 共享组件单次消耗且排除寄存件）与 `default_recipe_graph()`；实现 `empty_sockets`、`can_socket`（满孔/寄存拒绝直接镶嵌）、`analyze_dismantle`（列出销毁装备、可回收与邪异词条）及 `assess_sockets_and_curses`（R11 剩一孔→R12 已用超绝蛙→R13 停止提醒留孔；R13 折扣补命与背包邪异、发条诅咒独立处理）。
- **T20–T21 多步预算枚举与结构化建议**（`midway/engine/budget.py`、`test_v07_budget.py`）：实现 `BudgetOffer`/`ReserveRequirement`/`BudgetContext`/`ActionStep`/`ActionPlan`/`BudgetDecision`、`format_gold`、`effective_price`（已折扣价禁止再折）与无副作用 `plan_budget(ctx, *, recipe_graph=None)`；覆盖 §3.2 R13 1,900 金示例（缺命首条「先补一命，余 1,100 金，卷轴还差 700 金」/ 满命「可合弩炮，余 100 金」，绝不扣款）、§4 2,640 金两步预算示例（机动余额 40 < 刷新费 75 拒绝付费刷新，首要比较立刻购买/合成与钉住，输出完整重算触发条件）、双买累计金额/空位/共享组件校验（杜绝隐式吞入第三货位或将多货位合成误判为单步合成、`do_not_sum_balances=True`）、R13 折扣补命与双净化分步结算及未知金币/必留费用/货位价停发具体金额建议。

在 MidwayAdvisor 目录运行（PowerShell 5.1）：

~~~powershell
..\.venv\Scripts\python.exe -B -m unittest -v
..\.venv\Scripts\python.exe -B -m unittest display_checks -v
$env:QT_QPA_PLATFORM='offscreen'; ..\.venv\Scripts\python.exe -B -m unittest desktop_checks -v
..\.venv\Scripts\python.exe -B -m unittest capture_checks.ImageTests -v
..\.venv\Scripts\python.exe -m pip check
~~~

| 范围 | 本次结果 |
|---|---|
| `unittest -v`（含 `test_v07_state`、`test_v07_recipes_sockets`、`test_v07_budget` 及全部既有测试） | 122 项（121 通过、1 项离屏/沙箱下真实 Win32 热键冒烟跳过） |
| `display_checks.py` | 2/2 通过 |
| `desktop_checks.py`（offscreen） | 6 项（5 通过、1 项 `MIDWAY_NATIVE` 跳过） |
| `capture_checks.ImageTests` | 1/1 通过 |
| `pip check` 与标准库隔离 | 无依赖冲突；`midway.domain`、`midway.state.*`、`midway.engine.*`、`app`、`engine`、`sync_data`、`midway.data.*`、`midway.vision.*` 禁用 `PySide6`/`av`/`winrt`/`cv2`/`numpy`/`PIL`/`PyInstaller` 均正常导入，零新增打包文件 |

## v0.8（T22–T27）复验（全英雄模板、18 NPC、终局分支与 62 路线回放）

本轮全部 v0.8 模块均为纯 Python 标准库实现（未新增第三方依赖或打包脚本），当前状态为**已完成（仅模拟/单测验证）**（真实游戏实机画面接入与长时运行待后续阶段验证）。

- **T22–T24 全英雄模板、队伍评估与动态构筑路线**（`midway/engine/build.py`、`test_v08_builds.py`，17 项）：覆盖 `heroes.json` 全 31 位英雄的多定位模板（`frontline`/`waveclear`/`single_target`/`sustain_save`）、互不重叠的主备纪念品触发前置、关键组件/替代件/转型条件与双站证据来源，对低样本（<2,000）、补丁/日期偏差与缺失结构化配方输出透明降级说明；`evaluate_team` 在队友未填满时仅提示分工、绝不假定缺失光环，仅对已确认 `allied_auras` 下调重复光环价值；`select_route` 在 1 次商店未见主件时保持主线，连续 2 次不同商店未见触发备选路线，`route_locked=True` 时绝不自动切换。
- **T25–T26 18 个 NPC 四态交互与难 6+ 终局分支**（`midway/engine/npc.py`、`midway/engine/endgame.py`、`test_v08_npc_endgame.py`，21 项）：完整实现 §4 清单全部 18 个 NPC 模板与 `present`/`absent`/`completed`/`insufficient_info` 四态共 72 种组合核验（支持顶层属性与 `ctx.fields` 校验、精确允许房间区间文案、老滑头 R8→R10 跨 R9 唯一保命/移速装警示、超绝蛙空孔检查、拉比克卷轴≠书、波戈邪异诅咒优先与福尔图娜门槛判断）；实现难 6+ 隐藏线四阶段状态（`intent`/`has_book`/`book_delivered`/`teleported_hidden`）与 `delivery_failed` 回退常规 R14–R15、R16 独立分支标号、全回合战斗阶段 `hide_overlay=True` 及 R4 战后 `close_shop_card=True`。
- **T27 31 英雄双路线回放与缺口报告**（`midway/engine/__init__.py`、`midway/engine/replay_v08.py`、`test_v08_replay.py`，10 项）：扩展 `midway.engine` PEP 562 延迟导出（`budget`/`build`/`npc`/`endgame`/`replay_v08`）；对全部 31 位英雄各执行 1 条主线（R0→R1→R4→R6→R8→R11→R13 备战/战斗→R14）与 1 条偏离路线（不完整队伍→R1 卷轴≠书与单次商店未出→R4 关商店卡→R6 两次未出切备选及 `route_locked=True` 防自动切校验→R8 寄存/福尔图娜→R11 满孔超绝蛙警示→R13 拉比克交书与战斗隐藏→R16 独立隐藏分支，并覆盖交书失败回退 R14），显式输出 `缺配方`/`低样本`/`补丁冲突` 缺口并通过 `assert_no_unfounded_damage_pct` 拦截无依据精确伤害/DPS 百分比。

在 MidwayAdvisor 目录运行（PowerShell 5.1）：

~~~powershell
..\.venv\Scripts\python.exe -B -m unittest -v
..\.venv\Scripts\python.exe -B -m unittest display_checks -v
$env:QT_QPA_PLATFORM='offscreen'; ..\.venv\Scripts\python.exe -B -m unittest desktop_checks -v
..\.venv\Scripts\python.exe -B -m unittest capture_checks.ImageTests -v
..\.venv\Scripts\python.exe -m midway.engine.replay_v08 --summary
..\.venv\Scripts\python.exe -m pip check
~~~

| 范围 | 本次结果 |
|---|---|
| `unittest -v`（新增 `test_v08_builds` 17 + `test_v08_npc_endgame` 21 + `test_v08_replay` 10 = 48 项及全部既有测试） | 170 项（169 通过、1 项离屏/沙箱下真实 Win32 热键冒烟跳过） |
| `display_checks.py` | 2/2 通过 |
| `desktop_checks.py`（offscreen） | 6 项（5 通过、1 项 `MIDWAY_NATIVE` 跳过） |
| `capture_checks.ImageTests` | 1/1 通过 |
| `midway.engine.replay_v08 --summary` | 退出码 0（`hero_count=31`、`total_replays=62`、`passed_replays=62`、`heroes_with_gaps=31`、`gap_counts={"缺配方": 31, "低样本": 10, "补丁冲突": 0}`） |
| `pip check` 与标准库隔离 | 无依赖冲突；23 个核心模块禁用 `PySide6`/`av`/`winrt`/`cv2`/`numpy`/`PIL`/`PyInstaller` 正常导入，零新增打包文件 |
