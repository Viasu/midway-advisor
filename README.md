# Midway Advisor v0.9-dev · 全英雄回合助手

Windows 优先，Python 3.11 或以上。网页模式只用标准库。先完整解压到可写目录。建议双击「离线启动.bat」，需要后台联网更新时使用「启动.bat」。浏览器会打开本机页面，保留命令窗口，退出时在命令窗口按 Ctrl+C。macOS 或 Linux 可在解压目录运行 python3 app.py。首次启动无需等联网完成，先用内置快照。局内输入只发往 127.0.0.1 的随机端口，默认仅在内存中保存。主动勾选授权并提交研究记录后，才写入本地研究文件。刷新网页会清空本局会话。

## 桌面回放与覆盖层

双击「回放与覆盖层.bat」。本机已在项目根目录安装独立环境。新机器从仓库根目录执行以下命令。

~~~powershell
python3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-desktop.txt
~~~

- 「示例对局」载入固定事件。按右方向键逐步查看狙击手选人、R6 购买、R13 补命、战斗隐藏和下一局。空格播放或暂停，H 在本窗口内切换建议。切走或最小化会收起卡片。
- 「截图目录」按文件名自然顺序每秒一张。「打开录屏」支持 MP4、MOV、WebM、MKV 和 AVI，静音回放，支持 0.25–4 倍速、向前逐帧和回到开头。实际速度受本机解码和绘制速度影响。
- 先选择媒体，再点击「打开手动控制台」，在浏览器输入后切回回放窗口查看建议。最新打开的配对控制台接管本窗口。重新载入文件或示例时解除绑定，需要重新打开控制台。媒体本身不生成推荐，手动输入不会跟随画面自动更新。
- 关闭桌面窗口或从系统托盘点击「退出 Midway Advisor」会注销全局快捷键、停止捕获并关闭本地服务。Windows x64 便携版可完整解压后双击 `MidwayAdvisor.exe`，也可继续通过仓库根目录 `.venv` 与「回放与覆盖层.bat」运行。便携版构建使用 PyInstaller，运行 `python build_windows.py --output release/新的输出目录`。

### 全局快捷键与系统托盘

- 默认全局显隐建议快捷键为 `Ctrl+Alt+H`（Windows 下基于 Win32 `RegisterHotKey` + `MOD_NOREPEAT`，不拦截其他按键）。按下后可在游戏/外部窗口前台时直接切换建议卡片显隐，并与顶部「显示建议」按钮和托盘勾选状态保持同步。
- 点击顶部「快捷键: …」按钮或托盘菜单「设置全局快捷键…」可改键（至少包含一个修饰键 Ctrl / Alt / Shift / Win，并支持一键恢复默认）。新快捷键生效后原子写入本地配置文件 `%APPDATA%\MidwayAdvisor\settings.json`（可通过环境变量 `MIDWAY_CONFIG_PATH` 覆盖路径）；配置损坏或缺失时自动回退默认值。
- 若快捷键被其他程序占用（如错误码 1409）或当前平台不支持注册，程序不会崩溃或阻塞启动：顶部会显示提示条与「快捷键失败 · 改键」按钮，改键失败时会保留原先已生效的快捷键，且仍可通过窗口内 `H` 键或系统托盘控制显隐与退出。
- 系统托盘提供「显示 / 隐藏主窗口」（单击或双击托盘图标亦可切换）、「显示建议」、「打开手动控制台」、「设置全局快捷键…」和「退出 Midway Advisor」。隐藏主窗口至托盘后可继续保持外部窗口覆盖层工作，并随时从托盘改键、恢复窗口或干净退出。

### 绑定外部窗口与截图（Windows）

1. 打开一个普通测试窗口。在桌面助手点击「绑定外部窗口」，按标题或 PID 搜索。遇到同名窗口可看 PID 后面的十六进制窗口句柄。选择并确认后，助手只跟踪窗口位置。
2. 先开启「测试卡」，切回目标窗口验证右上角的位置和鼠标穿透。也可以点「打开手动控制台」输入本局信息，切回目标后查看建议。新控制台会关闭测试卡。上方「显示建议」是总开关，H 仅在助手得到焦点时可用。
3. 需要像素时点击「开始捕获」。Windows Graphics Capture 只针对选中的窗口，预览按客户区裁剪。Windows 可能显示系统捕获边框。截图不会触发自动识别、点击或购买。
4. 点击「保存截图…」选择 PNG 路径。保存的是点击时的原尺寸客户区，默认目录为系统图片文件夹。预览在本机内存中处理，程序不自动保存或上传画面。
5. 「停止捕获」清空预览并保留窗口绑定。「解除绑定」回到示例。切换目标、选择离线媒体或退出时清除旧帧，新目标需重新开始捕获。

目标失焦时只收起建议，预览仍可查看。目标最小化或隐藏时清空画面并释放捕获，恢复后按原开关状态重新启动。最小化助手主窗口不影响前台目标的卡片。跨屏时选择可容纳卡片且与客户区重叠面积最大的屏幕，空间不足时收起。

缺少组件时请在仓库根目录重新执行上面的依赖安装命令。系统拒绝、持续无有效画面或目标不兼容时可点击「切回手动」或直接在手动控制台提交新更新以恢复手动建议，亦可改用离线回放。检测到黑帧时会暂时禁止保存、收起建议，正常画面返回后恢复。黑帧检查使用抽样，无法判断具体原因。仅对允许采集的窗口使用，真实游戏和独占全屏尚未验证。

## 网页联动预览

点击「打开联动面板」查看本局建议。面板是普通浏览器弹窗，可移到副屏。修改或清空报价会撤下旧建议。进入战斗手动勾选「战斗中 / 暂停建议」，取消勾选恢复。刷新或重置会结束旧面板的对局，新局请重新打开面板。独立标签页互不共享输入。控制台长时间挂起时面板会清空，恢复心跳后重新显示。尚不支持自动识别战斗、失焦隐藏、透明置顶或点击穿透。

## 从选人到商店

1. 第一格选英雄，其余三格填队友。未填满时不推断缺位。选人时先看纪念品、前六级加点与常见终装。切换英雄清除个人装备、商品和技能偏好，换新局请点重置。
2. 设置回合、难度。R1 难 6+ 要走隐藏线时勾选目标，输入书的实际价格。R13 缺命时勾选并填下次实价。系统只预留一次，买完手动更新余额和新报价。
3. 选择目录里的英文名，点“加入已有”或“队友持有”。可直接粘贴标签，一行一个，区分大小写。更换队友后重新填写队友装备。手动指定技能会改变强化顺序，已有技能强化也影响同系排序。装备和纪念品采用统计站原名，当前不含完整中文别名。
4. 进入商店后填写当前金币和可用主格，点“加入商店”后补齐等号后的实际价格。价格填当前还需付的钱。仅录入当前可供比较的货位。同名货位分行填写，s1、s2 对应非空行顺序。价格暂时未知时写 `Ballista=`，免费请写 `Ballista=0`。换房会清空报价，同一房刷新时请替换原报价。确认完整货架后勾选「本房货架已完整确认」。新版引擎会计算首选、次选、缺口以及需重新计算的条件，完成操作后手动更新库存、金币和货架。多条方案互斥，不能把余额相加。格子未知时先核对容量。
5. 示例可选狙击手 R6，填 1900 金、可用主格 2，录入 `Ballista=1800`。再切 R13，重新录入该商品，难度 5，缺一命，买命报价 800。推荐会从可买转为先补命。点击「撤销上一有效输入」可恢复最近的有效状态，包括装备实例 ID；点击「核对本局记录」可回放本局手动状态事件。撤销功能保留最近 100 份有效输入。

### 新版构筑和高级输入

- 「当前构筑路线」显示主备路线、技能与目标装。填入已选纪念品后重算路线；完整确认不同商店未见主件后才累计缺货，取消确认会撤销该商店的缺货结论。勾选锁定后保持当前路线。
- 「终局进度与 NPC 确认」可选择隐藏线实际进度、复活次数和上限。NPC 观察以模板 ID 为键，例如 `{"bristleback_shop":{"present":true}}`。按界面候选列表补充 `fields` 中的必要信息，缺字段时显示核对提示。
- 「装备实例与特殊报价」允许用 JSON 数组填入详细装备或货位，分别覆盖对应的普通文本列表。装备可声明 `uid`、`location`、`slot`、`socket_capacity`、`augments`、`negative_effects`、`due_room`。寄存装备排除在可用配方之外，到期后提示核对归还。商品可声明 `pinned`、`actions`、`augments`、`already_discounted`。诅咒记录可声明 `curse_id`、`name`、`location`、`cleansable`、`price`，金额未知时留空。
- 明确选择战斗或结算场景会收起联动面板和桌面覆盖层，取消此状态后重新计算。手动暂停会撤下旧卡片。

## 全英雄更新

- heroes.json 是本版已核对的 31 位英雄及两站独立链接。贝格至友的 bex 与 bex-bogg 已关联。新英雄加入时需要补充映射及角色，不会猜测未知英雄 ID。
- seed.json 内置 31 位英雄的两站统计快照。MidwayStats 的页面日期为 2026-12-19，包含 310 条终装、310 条强化、248 条开局纪念品和 474 个技能顺序位置。DotaCounterPick 标注 2026-12-20，包含 248 条后期物品记录，以及队友和纪念品推荐。条目按英雄计数，同一件物品会重复出现。两站展示的是热门或节选数据，不含模式全部物品和每次商店货架。
- app.py 启动后后台检查，站点解析由纯标准库适配器目录 `midway/data/` 负责并记录来源与解析器版本元数据。缓存有效期 6 小时，进程持续运行期间每 6 小时再检查一次。关闭程序后不再运行，不注册系统定时任务。每站按 robots.txt 检查，顺序读取，每页至少间隔 2 秒。全部读取可能耗时数分钟。成功后校验并备份上一份有效缓存至 `cache.prev.json`，再原子替换 `cache.json`；控制台每 10 秒检查状态，本局固定原快照，重置后启用新数据。更新失败保留原缓存，当前缓存损坏时依次自动回退至 `cache.prev.json` 或内置 `seed.json`。页面日期不因检查成功而更新。
- 强制刷新可运行 python sync_data.py，之后重启面板。完全离线用 python app.py --offline。站点访问限制、改版、网络失败均可能中断同步。建议个人本地使用，再分发前单独核实授权。网页公开可读不等于开放批量授权。
- 两站均使用 OpenDota，展示不同分母的 30 分钟以上长局。双站同时支持只用于辅助判断，绝不把样本量相加。英雄、阶段、实际支出、已持装备、队伍缺口、目标首领先决定顺序。终装数据只作构筑倾向，R6 起才以相对各自基线的方向辅助比较。没有估计买入导致的胜率变化。
- 当前会话使用多定位英雄模板、动态构筑、孔位及多步预算。双站热门数据用于辅助排序和单件参考。纪念品触发条件与各英雄实际可售货位仍需结合实机核对。
- 页面手动录入，桌面支持捕获预览和覆盖层。离线 OCR 支持已配置的画面模板、文字区域和动态货位定位，识别字段经双帧核对后可进入人工确认流程。简中实图配置覆盖本项目提供的特定布局，跨英雄与布局的识别准确率仍需独立样本。

三个 Windows 启动脚本默认载入 [7.42a 配方档案](midway/engine/profiles/7.42a.json)。档案有 132 条路线、123 个目标，覆盖离线统计种子中的 50 件可合成装备。阿哈利姆魔晶是直购件。各路线保留来源、组件数量、卷轴和有证据的参考卷轴金，预算使用当时确认的货位实价。

R4、R9 看到货架时，可以选择「商店已打开」后填入报价做预算。只有确定所有候选已录入后，才勾选「本房货架已完整确认」。

用 `MIDWAY_RECIPE_PROFILE` 可指定其他已核对档案。直接运行 Python 且未设置该变量时使用历史基线，便于复现旧记录。档案使用 `schema_version:1`、`verified:true`、`patch`、`recipes` 和 `aliases`。`inherit_baseline:false` 使用独立配方图。继承基线时通过 `replace_targets` 明确替换目标。每局固定配方图及其标识。

~~~powershell
python -m midway.engine.recipe_catalog
python -m midway.engine.recipe_catalog --profile midway/engine/profiles/7.42a.json
~~~

新英雄待映射可通过保存的站点英雄列表 HTML 进行离线核对，未知链接仅列为候选，不改动现有目录：

~~~powershell
python -m midway.data.roster --catalog heroes.json --source ms --html roster.html
~~~

## Build 配装参考

在「当前构筑路线」下展开「Build 配装参考」，查看所选英雄的高频成装、古董、纪念品和常搭组合。装备和纪念品可在左侧目录中选取。样本为 [Midway Builds 的 31 位英雄页面](https://midwaybuilds.me/heroes/)汇总的 2,629 场公开胜局，冻结于 2026-12-17，游戏数据标识为 `7.42a-0f3150c9`。比例是装备在该英雄公开胜局中的持有率，纪念品组合显示同场出现次数。各英雄页的出处可从面板直接打开。[数据口径](https://midwaybuilds.me/about.html)

配装使用 [本地快照](midway/data/build_priority.json)，支持离线查看并加入手动录入目录。实时排序、预算和对局评估沿用已有规则与证据。

## OpenDota 可选研究入口

「本地研究记录」允许在完整确认货架后，明确授权、选择实际动作与货位，记录当前行动前状态。记录存在 `research-journal.json`（可用 `MIDWAY_RESEARCH_PATH` 指定位置），与 `events.json` 独立。同一目录下的 `research-journal-snapshots` 保存已记录动作对应的统计快照，用于可重复的离线评估。局后填写比赛 ID、人工核对结果并关联；研究文件不会自动发送。离线核对入口如下，四份文件均由研究者提供，比赛数据以比赛 ID 为键，人工核对表以本地 run_id 为键。核对报告包含命中数与排除原因，暂未进入实时排序。

~~~powershell
python -m midway.data.research_verify --journal research-journal.json --confirmations confirmations.json --matches matches.json --hero-ids hero-ids.json
~~~

人工核对项包含 `slot`、`patch`、`verified_mode`、`verified_player`、`verified_patch`、`verified_before`；英雄映射必须使用独立核对的游戏英雄 ID。比赛元数据需与槽位、英雄、补丁和结果一致。

核对报告可交给 `midway.data.research_evaluation` 生成整局隔离的训练、测试和跨日期边界排除清单。`--generate --snapshots` 可以重算规则、规则加两站统计，以及再加入同上下文历史信号的三种策略。`--recipe-profile` 指向行动时使用的配方档案。样本缺失、统计日期不适用或配方档案不一致时拒绝相应预测，历史策略需要至少 40 场独立训练对局支持且区间分离。可选 `--predictions` 仍支持外部预测。输出覆盖率、行动一致率及按整局统计的关联结果。

~~~powershell
python -m midway.data.research_evaluation --verified verified.json --cutoff 2026-12-20
python -m midway.data.research_evaluation --verified verified.json --cutoff 2026-12-20 --generate --snapshots seed.json --recipe-profile midway/engine/profiles/7.42a.json

python real_shop_evaluation.py --profile midway/engine/profiles/7.42a.json
~~~

[真实商店截图推荐评估](真实商店截图推荐评估.md)记录 8 张实战截图的局部预算回放。本批截图缺少完整候选、实际动作和比赛结果，可纳入行动一致率和胜率评估的真实对局仍为 0。

默认不访问个人比赛。只有在解压目录自行提供 events.json 时，后台才会在统计站检查结束后按其中的公开 match_id 请求 OpenDota。每批最多 30 个不同比赛，去重并核对模式和槽位。成功的配对写入 matched.json，仅存本地。没有比赛 ID 和行动前的选项时不推测被放弃的商品。网络请求仅发送比赛 ID，禁止把密钥和账号填入文件。

events.json 是 JSON 数组，每项包含 match_id、slot、hero_id、patch、hero（heroes.json 英文键）、difficulty、depth、route、room、scene、state_key、offered（完整行动名称列表）、chosen、verified_mode 和 verified_before。末两项须在人工核对本模式、玩家和真实选择前截图后才设为 true。game_mode=19、lobby_type=12、四名人类只是第三方初筛。记录必须来自许可范围内。state_key 要保持同一规则，包含行动前库存、队伍、命数、金币和报价，不能含最终结果。

history.py 保留 v0.3 的分组去重与 Wilson 区间。程序接口 engine.plan(data, state, records) 只有在传入同条件记录、全部候选匹配且每项至少 40 场、领先项区间不重叠时才优先采用历史关联。当前网页没有输入如此精细的上下文，默认只走两站统计和本地规则，不把 matched.json 自动混入排名。OpenDota 配对流程未用实际玩家对局验证。

## 验证与调试

核心决策与状态引擎现包含纯标准库 v0.7 与 v0.8 模块：`midway/state/`（事件溯源状态机、去重与旧帧丢弃、看见/购买/寄存/归还分离、撤销回放及可选本地 SQLite 存储）与 `midway/engine/`（带数量与环检测的配方图 `recipes`、孔位/拆解/超绝蛙/诅咒规则 `sockets`、多步预算枚举与短缺/重算条件输出 `budget`、31 英雄多定位主备模板与队伍/动态转型规则 `build`、18 个 NPC 四态交互 `npc`、难 6+ 终局分支与回合触发矩阵 `endgame`，以及全英雄双路线端到端回放与缺口报告 `replay_v08`）。

在程序目录运行 `python -m unittest -v`。测试覆盖全英雄、R0–R16、本机 HTTP 新引擎、撤销与研究授权、预算、构筑、NPC、视觉确认、模板匹配、研究核对及数据回退。独立实机浏览器检查为 `python -m unittest browser_checks -v`，使用临时配置启动 Chrome 或 Edge。可用以下命令核验样本清单和全英雄回放摘要：

~~~powershell
python -m midway.vision.manifest --manifest tests/fixtures/sample_manifest.json --annotations tests/fixtures/sample_annotations.jsonl --check
python -m midway.engine.replay_v08 --summary
~~~

### 离线视觉模板

`midway.vision.templates` 支持用户提供的实际画面裁剪模板，在指定区域匹配精确像素并拒绝多解。模板 JSON 为数组，每项含 `scene`、`layout_id`、`anchor_id`、`reference`（相对模板文件的参考图路径）、`crop` 和 `search_region`（`x/y/width/height`）。每种场景至少准备两个独立、互不重叠的锚点。单张截图只供核对，两帧必须连续且场景一致才可能通过确认门槛。需要桌面依赖 PySide6。

~~~powershell
python -m midway.vision.templates --templates anchors.json frame001.png frame002.png
~~~

Windows 桌面可直接点击「OCR 合成示例」，等待第一帧显示待核对字段，点「下一帧」等待双帧确认，再点「核对识别并生成建议」。示例仅含合成商店字段，在英雄下拉列表选择狙击手。确认 1900 金、R6、难度 5、2 个空格、Ballista 报价 1800 后，将在当前离线画面显示剩余 100 金的建议；切换帧撤下旧卡片。

实际图像的识别配置支持每个布局配置参考截图、语言、两处场景锚点、字段 `box`、精确名称 `aliases` 及数值范围。货位按自身锚点位置移动字段框。也可为同一字段分别配置文字区域和图标区域，图标区域使用 `icons:[{"image":"icon.png","value":"Ballista"}]` 指定已核对的本地图标裁剪及规范值，并要求同宽高比、精确像素匹配；文字与图标冲突时拒绝该字段。使用「选择识别配置」后再打开截图目录、录屏或已授权捕获的窗口；点击核对按钮可查看原识别截图和可编辑的输入，确认后生成建议。切换本地画面时等待当前帧认领；外部实时窗口的核对建议作为该截图的历史结果展示，避免悬挂过期价格。

### 迷乱图鉴离线识别目录

[本地快照](midway/vision/miluantujian.json)保留 31 位英雄、208 条技能图标索引、1,892 条英雄池关联、183 件装备、186 件纪念品和 25 个首领/NPC 索引。包含公开来源链接与装备图标的 8×6 颜色特征。图标原件仍通过来源链接核对，离线识别无需请求站点。[英雄图鉴](https://miluantujian.com/heroes) · [装备图鉴](https://miluantujian.com/items) · [纪念品图鉴](https://miluantujian.com/souvenirs) · [首领与关卡](https://miluantujian.com/stages)

选择 [简中 1440p 真实截图配置](midway/vision/profiles/zh_cn_1440p/profile.json) 后，英雄、装备标题和纪念品名称会使用图鉴补充的精确别名。对已标定的商店标题图标，识别器仅接受距离及区分度都符合阈值的结果。文字与图标冲突时留待核对。英雄肖像仅保留来源索引，局内英雄通过名称 OCR 确认。

商店标题与「总计」会出现在核对窗口的独立信息行。实际购买行及实价由用户依据截图录入，组总计不进入购买预算或完整货架核对。例如截图 `054222` 的魔鬼意志组总计 1,100 金，对应的是当时的卷轴。

用 `Test picture` 的 8 张真实商店图回放，32 组均识别出标题和总计，其中 28 组有达到阈值且与最终结果一致的图标匹配。Qt 核对窗口验证了魔鬼意志组总计的显示与实际购买列表的隔离。该样本只覆盖虚无之灵的 1440p 布局。

~~~powershell
python -m midway.vision.ocr_pipeline --profile profile.json frame001.png frame002.png
python -m midway.vision.ocr_live_check
python -B doctor.py --desktop --ocr
~~~

合成商店与已有简中真实截图用于本机 WinRT OCR 回归。像素锚点只对已配置的同宽高比模板有效，其他布局需要重新采样。视觉评价默认排除合成样本。OCR 在本机运行，临时区域图像在操作结束后清理，无额外模型下载。真实回放仍缺多英雄、其他分辨率和完整连续实战样本。

### Windows 短时及正式耐久检查

使用仓库 `.venv`，在交互式 Windows 桌面单独运行以下模块。捕获对象是测试程序自己创建的普通窗口；如系统要求前台焦点，点击测试窗口即可。

~~~powershell
$env:MIDWAY_NATIVE='1'
python -m unittest browser_checks -v
python -m unittest desktop_checks -v
python -m unittest vision_desktop_checks -v
python -m unittest capture_checks -v
$env:MIDWAY_ENDURANCE_SECONDS='60'
python -m unittest capture_checks.WindowsTests.test_endurance -v
~~~

正式耐久时长可设置 `MIDWAY_ENDURANCE_SECONDS=7200`。当前已实测 60 秒普通测试窗口捕获，未达到两小时正式验收时长。程序默认保持本地运行，不做安装包或发布部署。

示例测试使用内置快照，站点榜单大改时建议在新解压目录重测。局内数值和终局策略依据用户提供的《迷乱奇境装备与回合攻略》、v0.3 方案及以下来源。技术范围以本版代码为准。

- https://midwaystats.com/
- https://dotacounterpick.com/midway-of-madness
- https://github.com/odota/core
- https://shrinecodex.com/about

### 本次实测记录

两站在线全量抓取成功，31 位英雄的 62 个详情页解析结果与内置快照逐字段一致。另以 62 页内容回放核验更新、缓存命中及完整性校验。6 组自动化测试通过，包含 527 个英雄与回合组合及本机 HTTP 服务请求。527 项仅验证基本输出和商店开关，不代表 527 种推荐都经过实战评测。网页脚本通过语法检查，未在 Windows 上做浏览器视觉验收。无实战、无个人账户接入。
