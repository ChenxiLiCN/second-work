# second-work 项目与当前对话详细交接文档

生成日期：2026-09-15。用途：上传到普通 ChatGPT 对话，接续研究分析与开发协作。

本文是基于本次对话、已读取的历史导出摘要、实际实验日志和代码检查整理的交接资料，不是逐字聊天记录，也不包含模型内部推理、账号认证信息或系统提示词。历史完成情况与本次实际验证分别注明。新对话不能仅凭文中的本地路径读取电脑文件，需要用户上传所需材料。

## 1. 给新对话的启动提示

请先完整阅读本文，再接续 second-work 项目。项目目标是在保持 HINSCAN 非独立模型精确聚类语义的前提下，通过离线原始关系索引和在线按需计算，减少元路径投影图物化及重复相似度计算，提高时间效率。

目前 Majority 多数覆盖组方案已经实现，并在三组服务器实验中通过输出校验，但没有明显优于已有 mode 9 control。下一轮剩余扫描诊断代码已经完成、本地验证并同步到用户桌面项目，尚未收到该轮服务器结果。首先确认用户是否已经运行诊断；若提供结果，读取 status.json、comparison.tsv 和三组日志，依据计算量变化判断下一步。不要把已完成的诊断代码开发再做一遍，也不要直接宣称新方法实现了 10 倍加速。

用户用 Git 自行传输代码，但明确不需要助手操作 Git。代码应直接落在 C:\Users\lcx\Desktop\second-work，不能只留在 Codex 的独立工作区。不要主动提交、推送、切换分支或要求用户改用压缩包传代码。实际大数据实验在 Linux 服务器运行，本地只跑小型合成数据验证。请用中文沟通。

## 2. 当前产品问题及交接方式

用户问：当前 Codex 对话能否进入其订阅账号的普通 ChatGPT 对话；如果不能，请生成详细文档。

当前可用工具未提供把既有本地 Codex 任务转换成普通 ChatGPT 对话的操作。查阅的官方文档没有确立这种直接迁移能力，因此不作“已同步到 ChatGPT”或“所有产品版本都绝对不能迁移”的断言。本次交付采用文件交接：用户将本文上传到目标 ChatGPT 对话，获得可继续工作的项目上下文；这不等于原始消息历史被导入账号。

核对的官方资料：

- https://learn.chatgpt.com/zh-Hans/docs/projects
- https://learn.chatgpt.com/docs/import

共享链接、远程主机移交、创建云端任务与转换为普通 ChatGPT 对话不是同一操作。本次没有创建新任务、发布共享链接或发送内容到其他对话。

## 3. 项目目标和边界

项目名称：second-work，用户的第二项研究工作。

研究对象是异构信息网络上的社区检测，基于 HINSCAN，关注元路径转换图构造和后续结构相似度计算的时间开销。历史目标是设计离线或半离线索引，使在线查询尽量避免完整投影图物化，争取显著加速。讨论中采用 10 倍作为性能目标，但尚未达成三组查询均有 10 倍提升。

核心约束：

- 精确输出优先，不能以近似结果代替当前 HINSCAN 语义。
- 离线索引依据原始图和 schema 构造，不为某个查询预存完整元路径投影图或相似度表。
- 在线允许使用严格证明的过滤、提前完成和精确回退。
- 研究工作与 WHINSCAN 方向分开，避免混淆。
- 基准、计时边界、参数语义、正确性证据必须清楚标注。

## 4. 路径与协作要求

| 用途 | 路径 |
| --- | --- |
| 用户实际维护和上传的 Windows 项目 | C:\Users\lcx\Desktop\second-work |
| 服务器项目 | /home/lcx/Desktop/second-work |
| 本地服务器结果目录 | C:\Users\lcx\Desktop\second-work\server-results |
| 本次 Codex 自动创建的独立工作区 | C:\Users\lcx\.codex\worktrees\972f\second-work |
| 历史干净对话导出 | C:\Users\lcx\Desktop\second-work\codex_clean_conversation_exports\clean_conversation_combined_20260914_005943.md |
| 历史参考论文目录 | C:\Users\lcx\Desktop\第二项工作\社区检测异构图论文参考 |

独立工作区是另一份项目文件副本，不是桌面目录的自动同步视图。此前助手把诊断改动留在该副本，用户从桌面目录上传代码后服务器找不到新脚本。这个交付问题已经处理：7 个文件复制到桌面目录，并逐个 SHA256 比对一致。用户明确表示不需要助手操纵 Git。后续应沿用这一要求。

## 5. 历史研究方向

根据旧对话导出摘要，先前阅读涉及 HINSCAN、SCAN/pSCAN、动态结构聚类、PathSim、异构图 community search/core/truss 等方向。

旧讨论认为，某些非独立模型查询的元路径投影构造可能远贵于 pSCAN 本身；sketch 或 Louvain 类方法不能直接保证 HINSCAN 的阈值边、core、hub、outlier 语义。因而选择“严格过滤或索引证明，加精确回退”的路线。

这些是历史研究记录，不是本文对所有原论文的重新核验。正式写论文时必须回到原文验证引用、适用条件和复杂度，不能仅引用本交接文档。

## 6. 已有实现与语义

### 6.1 基础 control

核心可执行程序是 bri_query_core_connectivity，使用 mode 9，即 BlockExecutionMode::CoreConnectivity。它读取 base.bri，按需构造因子结构并运行现有 pSCAN 路径。

已有统计包括候选枚举、精确相似度检查、witness 访问、邻域生成、流式检查、缓存命中及各阶段时间。

### 6.2 Majority 方案

离线程序 mgi_build_index 生成：

- base.bri：原始关系与已有 BRI v2 两跳元数据。
- groups.mgi：原始关系双向多数覆盖组 CSR 索引。

在线程序 mgi_query_index 的流程：

1. 读取并校验索引，解析元路径和参数。
2. 分层连接与可达性分析。
3. 对满足证明条件的整个连通分量提前完成核心或非核心判定。
4. 为剩余源顶点构造 selected FactorIndex。
5. 用原有 mode 9 pSCAN 精确处理剩余部分。
6. 将剩余结果映射回原顶点并合并提前完成的结果。

不支持安全快速路径的情形会走已有回退，例如同类型有向关系。不能把“不支持 fast path”当成运行失败或当成已使用多数覆盖证明。

### 6.3 参数及输出

- semantics_version = hinscan_nonindependent_v1。
- 对外 mu 包含自身；当前实验 mu=5。
- 底层 pSCAN 计其他邻居，传入 pscan_other_mu=4。
- algorithm = majority_layered_v1。
- fallback_block_mode = 9。
- 正确性要同时检查 result 和 roles；仅比较聚类数量不够。

## 7. 第一轮 Majority 服务器结果

结果包：20260913-214117-majority-_6d3yesl.tar.gz。

已实际读取 summary.tsv、runs.tsv、offline.tsv、status.json、环境声明、基线记录、control 和 majority 日志，以及验证日志。状态 all_passed=true，query_runs=3，offline_runs=3。每个查询只运行一次。

| 数据集 / 元路径 | epsilon | 重建基线计算秒 | control 在线秒 | Majority 在线秒 | 对基线加速 |
| --- | ---: | ---: | ---: | ---: | ---: |
| Yelp / U-R-B-R-U | 0.9 | 149.966319 | 16.676500 | 16.638233 | 9.0134x |
| IMDB large / movie-actor-movie | 0.5 | 42.060851 | 26.113200 | 27.511160 | 1.5289x |
| Foursquare / user-venue-user | 0.5 | 17.113781 | 9.555690 | 10.282882 | 1.6643x |

Majority 相对 control：Yelp 基本持平；IMDB 慢约 5.4%；Foursquare 慢约 7.6%。单次测试不能证明很小差异的稳定性。

### 7.1 计时与正确性限制

基线不是官方 HINSCAN 源码，而是本项目投影构造加上游 pSCAN 的重建基线。其计算时间为投影计算时间加 pSCAN 的 without IO 时间。

在线计算排除索引读取/验证和输出写入，包含证明、因子准备、扫描和合并。离线计算排除原始输入读取与索引写出。

三组聚类结果通过与上游基线哈希比对；角色结果与 control 比对。独立小型合成图 oracle 另外检验完整聚类和角色。上游基线不提供完整 HINSCAN 角色，不能把角色正确性说成“与官方完整 HINSCAN 全部输出一致”。

### 7.2 剩余计算

| 数据集 | 提前完成核心点 | 提前完成非核心点 | 剩余顶点 | 证明毫秒 | 剩余准备毫秒 | 剩余扫描毫秒 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Yelp | 1545 | 0 | 520594 | 181.632 | 903.310 | 15529.539 |
| IMDB large | 170 | 318008 | 363288 | 183.356 | 445.497 | 26802.042 |
| Foursquare | 0 | 574148 | 129410 | 297.453 | 813.344 | 8993.173 |

剩余扫描约占在线计算的 93%、97%、87%。accepted_groups 分别为 0、91、1；scalar_core_vertices 三组均为 0。因此不能从“接受了组”直接推导“大量核心点已提前完成”。

### 7.3 离线代价

| 数据集 | 离线计算秒 | 索引总字节 | 多数组准备秒 | 两跳元数据准备秒 |
| --- | ---: | ---: | ---: | ---: |
| Yelp | 3.660873 | 121917671 | 2.260121 | 1.255644 |
| IMDB large | 8.933576 | 378878604 | 5.818921 | 1.900420 |
| Foursquare | 166.955761 | 473199549 | 5.286901 | 160.323963 |

Foursquare 离线成本主要来自原有两跳元数据准备，不能全部归因于多数覆盖组。以本轮纯计算口径、每次重新运行基线为比较对象，约需 25 次同类查询摊平该离线成本；这不是对其他工作负载的通用保证。

## 8. 已复查的历史诊断

### 8.1 热点诊断

结果包：20260910-222419-hotspots-b_a4s3jh.tar.gz。

- IMDB/Foursquare 原始访问量相对于“每个工作行完整展开一次”的参考值，放大约 35.84 / 11.97 倍。
- 访问最重的前 1000 行仅占约 8.52% / 19.87% 工作量，问题并不只集中在极少数行。
- 这是 mode 11 的诊断，当前 Majority/control 是 mode 9，不能直接搬用耗时结论。
- 该访问量比值不是可实现加速比，也没有证明完整缓存所有工作行在内存上可行。

### 8.2 共享组证明诊断

结果包：20260911-111323-shared-groups-3btafmxx.tar.gz。

- IMDB/Foursquare 证明覆盖比例约 8.92% / 16.63%。
- potential_predicate_balance_ms 约为 -1825 / -49 毫秒，未显示净收益。
- 该诊断使用批次内未来检查信息，属于 hindsight 分析，不是已实现的在线算法加速。
- 不能只看到共享调用数量多，就宣称分组值得投入完整实现。

### 8.3 包含森林诊断

结果包：20260912-171914-containment-6h1pp2xv.tar.gz。

三组结构构建完成，但没有测在线查询加速。Yelp 各原始关系视图 parent_edges 均为 0。其余数据某些方向存在较多包含关系，也不能直接证明对当前元路径查询有用，必须结合对应关系和查询工作量判断。

## 9. 当前已经确认的代码开销

检查 FactorIndex::build_impl 发现，两跳元数据复用分支要求 sources == nullptr。Majority 调用 build_selected，在确实只保留部分源顶点时走选集构建路径，重新计算度数和倒排排序。

这解释了部分准备时间增长：IMDB Majority 剩余准备约 445 ms，而 control 因子准备约 56 ms；Foursquare 约 813 ms 对 131 ms。它不能独自解释全部扫描阶段差异。

尚待验证的主要假设：被提前完成的顶点主要是原本处理便宜的小分量或非核心点，耗时的候选访问和相似度计算仍留在剩余部分。这个假设有结果提示，但尚未由新诊断计数确认。

## 10. 已完成的诊断代码改动

以下 7 个文件已经同步到用户实际桌面项目，并在同步时逐个验证哈希一致：

| 项目相对路径 | 改动 |
| --- | --- |
| src/scan/LayeredCompletion.h | LayeredCompletionResult 保留 residual_factor 统计 |
| src/scan/LayeredCompletion.cpp | 剩余因子构建后保存 FactorIndexStats |
| src/tools/mgi_query_index.cpp | 输出 residual_diagnostics_version=1 与剩余扫描/准备统计 |
| experiments/audit_majority_cpp.py | 小图 oracle 校验新增统计、空剩余情况和计时关系，并对 mu=5 校验对照协议 |
| experiments/run_server_majority_diagnosis.py | 复用历史已验证索引，运行当前 control 与 Majority 并生成对照表 |
| experiments/test_server_majority_diagnosis.py | 诊断协议、输入完整性、错误处理测试 |
| experiments/README_majority_diagnosis.md | 运行方法、指标解释和历史证据记录 |

这次没有改变 pSCAN 核心算法、Majority 证明逻辑、索引格式或结果语义。新增计数使用内部已有统计，主要工作是把统计暴露到日志和比较表。

主要新增输出：residual_prune_ms、residual_core_ms、residual_noncore_ms、residual_role_ms、residual_candidate_vertices_emitted、residual_candidate_posting_entries_read、residual_exact_similarity_checks、residual_witness_entries_read、residual_adaptive_posting_entries、residual_adaptive_streaming_entries、residual_degree_compute_ms、residual_posting_order_ms、residual_used_roundtrip_metadata 等。

## 11. 验证状态

本次诊断改动完成时实际执行：

- 新 C++ 目标编译通过。
- 完整独立小图 oracle：127 个查询通过，检查聚类及角色，也包含上游聚类对照。
- Majority 相关 Python 脚本测试：9 项通过。
- 差异格式检查通过。
- 7 个交付文件同步到桌面项目，哈希逐个一致。

这些是前次开发完成时的验证结果，不表示文档生成当天重新完整测试了一遍。当前未运行 Linux 大数据诊断，未收到它的有效结果。

本地独立工作区缺少嵌入式 third_party/pscan 源码，因此本地验证时从桌面项目的现有上游源码编译了基线程序到独立工作区构建目录；本次修改的目标从新代码重新编译。没有复用旧 Majority 可执行程序冒充新版本验证。

历史导出另记载 verify_adaptive_fli 64800 cases 通过、Python 模型测试 32 项通过；它们是历史结果，不是本次诊断改动重新执行的检查。

## 12. 服务器运行及结果回传

用户自行通过 Git 上传桌面项目代码。服务器获得新文件后，从项目根目录运行：

```bash
cd ~/Desktop/second-work
python3 -B experiments/run_server_majority_diagnosis.py
```

脚本默认自动找到最新完整 majority_v1 原始实验目录；需要 retained index/base.bri 和 index/groups.mgi，以及历史环境和哈希记录。小型 tar.gz 结果包只含日志，不能替代真实索引目录。

指定历史来源的可选命令：

```bash
SOURCE_RUN="$PWD/server-results/20260913-214117-majority-_6d3yesl" python3 -B experiments/run_server_majority_diagnosis.py
```

脚本行为：

1. 检查来源实验完整性、固定查询参数和两个索引的哈希。
2. 编译所需目标，执行脚本测试和合成小图 oracle。
3. 对 Yelp、IMDB large、Foursquare 各执行一次当前 control，再执行一次 Majority。
4. 聚类和角色必须匹配历史已验证输出，再核对索引未变化。
5. 生成 comparison.tsv、每组 control/majority 日志、metrics.json、environment.json 和 status.json。
6. 打包为 *-majority-diagnosis-*.tar.gz；失败也留下状态和日志包。

成功标准：status.json 中 all_passed=true 且 query_pairs=3。

比较表 majority_to_control 是 Majority/control，小于 1 表示该项数量或时间下降；control 为 0 时比值留空。计数和时间分开解释。role_ms 已包含在 noncore_ms 内，缓存计时也嵌套在扫描阶段，不要把所有计时行相加。剩余扫描计数不包含证明阶段访问；总在线时间才覆盖完整在线流程。单次时间不能当成稳定性能结论。

文档生成时检查了本地 server-results 中名称含 majority 的文件，仅见原始 20260913 Majority 结果包；未见新诊断结果包。这不代表服务器一定未运行，只代表本地尚无可见回传结果。

## 13. 下一步决策

收到新包后，先看状态和正确性，再看计算量：

1. 对照候选数量和候选倒排访问量是否明显下降。
2. 对照 exact_similarity_checks 和 witness_entries_read 是否仍接近 control。
3. 对照邻域生成、流式访问和缓存命中/淘汰。
4. 检查度数重算、排序与元数据复用情况。
5. 区分证明开销、准备开销和剩余扫描开销。

若剩余计算量基本不降，主要假设得到支持，应优先考虑减少昂贵核心判定的访问与验证工作；不能继续只按删掉多少顶点评估方法。若计算量下降显著而耗时未降，再查内存访问、数据布局、准备开销和运行波动。若某个指标异常或校验失败，先排查实现或计时口径。

不要在尚未读取新数据时选定新的算法并声称会有效。每次只验证一个明确改动，保留精确结果对照。

目标规模也应清楚：Yelp 从当前约 9x 到 10x 还需在线时间降低约 10%；IMDB/Foursquare 约需再降低 85%/83%。后两者更可能需要显著减少算法工作量，不能承诺通过局部调优达成。

## 14. 新 ChatGPT 对话可能需要的附件

仅讨论现状时本文足够。继续分析实验时上传新诊断包，必要时附原始 Majority 包。继续检查代码时上传上述 7 个文件，以及 FactorIndex.cpp/.h、PscanOnFli.cpp/.h、ExactNeighborhoodCache.cpp/.h 和对应构建文件。普通 ChatGPT 无法仅凭本地绝对路径自动读取这些内容。

需要完整历史时，可附第 4 节所列的干净对话导出。本文件保留当前任务所需的事实和结论，但不是原始论文、源代码或实验档案的替代品。

## 15. 不要重复的错误

- 不要只改 Codex 独立副本而遗漏桌面项目交付。
- 不要替用户操作 Git；由用户自行上传和更新服务器。
- 不要要求 Git 用户必须用 scp/压缩包传代码；当前代码同步问题已经解决。
- 不要把合成测试日志中的预期失败样例当成真实数据失败。
- 不要混用 mode 11 历史诊断与 mode 9 当前性能。
- 不要把“相对物化基线加速”归功于 Majority 新增部分；必须同时比较已有 control。
- 不要把本地小图正确性通过说成新一轮服务器结果已经通过。

交接时的准确状态：诊断实现和本地验证完成，桌面代码交付完成，等待新一轮服务器诊断数据。
