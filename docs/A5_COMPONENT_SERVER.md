# A5-1024 组件消融实验

[统一算法](A5_UNIFIED_ALGORITHM.md) · [本地消融与研究问题](A5_COMPONENT_REVIEW.md) · [10 倍目标分析](A5_TENFOLD_ANALYSIS.md)

## 运行和回传

在 Linux 项目根目录执行

~~~bash
python3 -B experiments/run_server_a5_components.py
~~~

沿用 A6、A7 的数据和运行环境。程序从 server-results 查找完整、通过校验的 majority_v1 目录，复用其三份 base.bri 和聚类、角色参考哈希。若文件夹在其他位置，将 SOURCE_RUN 设为原始运行目录的绝对路径。只有以前的小型结果压缩包时，仍需要原服务器保留的 BRI。默认 BUILD_JOBS=2，LIMIT_SECONDS=7200 为每次查询的上限。构建目录默认 build-linux-a5-components。

先执行 C++ 完整投影对照、命令行对照与打包测试。每个数据集串行执行下表 16 种配置，第二轮反向。共 96 次真实查询。Yelp 为 U-R-B-R-U 与 ε=0.9，IMDB Large 为 movie-actor-movie 与 ε=0.5，Foursquare 为 user-venue-user 与 ε=0.5。μ=5 包含自身，缓存预算 32 MiB，A7-Cut 关闭。两轮固定顺序反转可减轻单向漂移，仍可能受共享负载和文件缓存影响。

默认保存到 server-results/时间戳-a5-components-随机后缀。回传末行 Send this archive 所示 .tar.gz。检查 status.json 中 all_passed 为 true、validated_runs 为 96、validated_rows 为 48。如失败请保留归档，里面包含失败前的日志。完整汇总仅计两个方向都通过的整组。

## 对照矩阵

| 名称 | 唯一改动或明确的组合改动 |
|---|---|
| full | 原 A5-1024，全部判据和原缓存策略 |
| no_endpoint | 删除端点补计及归属 ID 数组，仍计算各桶人数 |
| no_containment | 删除显式见证集包含判断，保留重复预算初始判据 |
| lean | 同时删除端点补计和显式包含判断 |
| no_owner_upper | 删除归属上界与每行未覆盖人数，保留下界 |
| no_owner | 关闭归属上下界与端点补计，保留共同表大小、包含和重复预算 |
| no_largest | 关闭逐对最大共同表下界，仍保留单表核心证明 |
| no_budget | 关闭重复预算的初始及动态判据，保留共同表免扫 |
| no_budget_shared | 在 no_budget 上关闭共同表免扫，保留通用前缀判据 |
| no_mask | 去掉位图分配、构建和比较，等价于 A4-D 路径 |
| no_budget_mask | 同时关闭重复预算与位图 |
| no_owner_mask | 同时关闭归属界、端点补计与位图 |
| no_seed | 取消单表核心证明，保留低闭度排除及连接阶段的星形证明 |
| no_star | 保留种子，关闭连接阶段的星形合并与对应的前缀跳过 |
| no_reuse | 资格阶段仍只判一次，撤销正记录分配并清空跨阶段覆盖信息，后续按需重查 |
| force_prefix | 绕过前缀入口的压力限制，等价行与点对缓存仍优先，流式回退的压力条件不变 |

force_prefix 专门观察主版本对缓存路径的敏感性，不能直接解释只在旧 64 位版本上出现的异常。原 A5-1024 可执行程序仍采用原参数格式。单独的 bri_query_ordered_a5_components 在其后多接一个配置名，拒绝未知名称及 μ≠5 的组件实验。

## 读表方法

- runs.tsv 每次查询一行，含 round 和 position。summary.tsv 为各图各版本两轮平均计时、两轮最大 RSS 与两轮一致的工作量计数。time_ratio_to_full 为该配置在线均值除以 full 均值，大于 1 表示改动后更慢。delta 列为本版减 full。
- online_compute_ms 包含 FLI、位图、聚类及角色计算，排除 BRI 加载和输出。summary_ms 只计互斥归属等摘要。mask_build_ms、qualification_ms、connection_ms、membership_ms 分别单列。子阶段计时可能嵌套，不能直接全部加总。
- 先看 exact_similarity_checks、witness_entries_read、adaptive_full_checks、candidate_posting_entries_read 和 mask_read_words。结合 mask_data_bytes、summary_bytes 以及 max_rss_kb 判断空间。另查 adaptive_hits、adaptive_misses、adaptive_evictions 和 adaptive_streaming_entries，防止把压力路径变化误当作单个判据的收益。
- 归属与位图有重叠。分别比较 no_owner 对 full、no_owner_mask 对 no_mask。共同表免扫比较 no_budget_shared 对 no_budget。种子、星形和跨阶段复用可能改变调度，需要同时看总量和各阶段，不将各个差值相加。
- 关闭点对判据时，检查候选调度、自动正判与后续请求的总账。关闭调度机制时允许轨迹变化，仍逐项核对输出和角色。所有配置必须通过原 BRI 指纹、参考结果哈希和两轮计数一致性检查。

## 已完成的本地验证

Windows MinGW Release 构建通过。C++ 验证器在 803 个 μ=5 的有效小图与缓存预算实例上执行 16 个配置，共 12,848 次。资格和点对判据对照核对顺序及答案，调度消融逐对核查真实交集和完整结果。另以 5 个显式输入执行 80 次组件查询，对照原版和独立投影，覆盖有端点独立收益的构造、重复边、二跳与长路径。归档测试以真实查询程序执行两轮 32 次小图查询，替代 Linux 资源统计包装和编译步骤。该验证不包含真实服务器计时。
