# A4-D 服务器配对验证

在 Linux 服务器的项目根目录运行

~~~bash
python3 -B experiments/run_server_v3a4.py
~~~

沿用 [V3-A 的环境与索引](README_v3a.md)。脚本自动寻找已验证的 majority_v1 目录，复用三份 base.bri 及聚类与角色参考哈希。若原目录在其他位置，可设置 SOURCE_RUN 指向该次运行的完整目录。需要 Python 3.10 及以上、CMake 3.20 及以上、支持 C++17 的 g++、/usr/bin/time 和 timeout。默认 BUILD_JOBS=2，LIMIT_SECONDS=7200 为每次查询的上限。默认构建目录为 build-linux-ordered-v3a4。

## 实验协议

程序先编译并执行回归测试，然后逐个数据集运行三版，每版一次，使用 32 MiB 邻域缓存，μ=5 包含自身。Yelp 使用 U-R-B-R-U 和 ε=0.9，IMDB large 使用 movie-actor-movie 和 ε=0.5，Foursquare 使用 user-venue-user 和 ε=0.5。

| 版本 | 资格阶段 |
|---|---|
| v3a2 | 保留原最大表与互斥归属界 |
| v3a4s | 在 A2 后加端点补计、见证集包含判断和共同表免扫 |
| v3a4d | 在 S 后加重复预算的初始接受与逐表累计接受、拒绝 |

只有资格归并掌握完整共同见证。每行仅启动一次，以源顶点 ID 标记所属见证，标记仅在这一行有效。共同表的命中数和游标一次写到表尾。每个私有表通过原单表排斥检查后才进入累计预算，包含此前缓存的完整部分且只累计一次。重复预算采用 64 位无符号计数。只把对真实交集成立的上下界存入对称点对缓存。连接和归属阶段沿用旧判定。

各版本都沿用原先的缓存压力条件，预算为零或逐出至少 1,024 次且逐出数大于未命中次数的四分之一时，才有机会进入 Prefix。命中等价因子或点对缓存的请求也会绕过 Prefix。因而上一轮 [Python 合成图工作量](../docs/V3_A4_VALIDATION.md) 不能预报服务器提速。

## 取回结果

默认目录为 server-results/时间戳-ordered-v3a4-随机后缀。取回终端末尾 Send this archive 打印的同名 .tar.gz 即可。成功时 status.json 的 all_passed 为 true 且 validated_runs 为 9。失败时也会尝试打包日志。结果表只收入三版均通过检查的数据集。脚本核对索引哈希、输出和角色哈希、调度计数与判定次数。小图验证器另逐对核查执行顺序、阈值等号、四槽溢出回查、前缀续读和反向缓存。

先看 summary.tsv 中每个数据集的工作量，再看计时。

- qualify_predicates 统计资格阶段的缓存请求，qualify_prefix_checks 统计实际进入见证判定的次数。qualify_prefix_reads 和 qualify_full_checks 对应资格阶段的前缀读取与回退求交次数。
- witness_entries_read 和 adaptive_full_checks 覆盖全部阶段。后者包含列表、位图和流式求交，求交本身可能提前结束。prefix_reads_saved_vs_v3a2 与 full_checks_saved_vs_v3a2 为相对同轮 A2 的净节省，允许为负。
- endpoint_accepts、containment_accepts、initial_accepts 为进入缓存前的互斥决策。shared_entries_saved 记录共同表未读后缀长度。budget_updates 为实际更新预算的私有表次数。budget_accepts、budget_rejects 为规则触发次数。这些局部计数不能直接当作相对 A2 的净收益。
- 缓存成本可结合 adaptive_hits、adaptive_misses、adaptive_evictions、adaptive_posting_entries、adaptive_streaming_entries 与 adaptive_intersection_units 判断。summary_bytes、summary_ms 记录摘要空间和构造时间，max_rss_kb 为整个进程的峰值内存。S 相对 A2 多存每目标点的归属和每见证的源标记，D 另加每目标点 8 字节总表长。
- online_compute_ms 包含临时 FLI、摘要和聚类，排除 BRI 加载与输出。speedup_vs_v3a2 的分子为同轮 A2 在线时间。共享服务器上每组一次的比值只作参考，本轮未重测 HINSCAN。
