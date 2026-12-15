# V2 有序扫描实验

在 Linux 服务器的项目根目录运行：

~~~bash
python3 -B experiments/run_server_ordered_v2.py
~~~

脚本从 server-results 中寻找完整的 majority_v1 目录，复用三份 base.bri。
依赖原目录中的环境、状态、索引哈希和参考输出哈希。可以在命令前设置
SOURCE_RUN="$PWD/server-results/20260913-214117-majority-_6d3yesl"
指定来源。历史结果小压缩包只含日志。构建需要 g++、CMake、Python 3、
GNU timeout 和 /usr/bin/time。BUILD_DIR、BUILD_JOBS、LIMIT_SECONDS、
RESULT_ROOT 可沿用原实验的设置。

脚本编译 Release 目标，执行合成图回归与命令行测试，再在每组输入上依次
运行 mode9、prefix、v2 各一次。三组查询分别为 Yelp U-R-B-R-U (0.9)、
IMDB large movie-actor-movie (0.5)、Foursquare user-venue-user (0.5)，
均使用含自身的 mu=5、32 MiB 邻域缓存预算。测试日志中的模拟坏输入由
单元测试捕获。查看最终结果包的 status.json，成功条件为 all_passed=true、
validated_runs=9。每组的三个版本都必须通过与历史簇和角色哈希的对照，
且索引校验通过，才能进入 summary.tsv。返回终端打印的 *-ordered-v2-*.tar.gz。

## V2 范围

V2 用独立顶点、原有两跳统计和完整 FLI 执行对称跨类型路径查询。核心块证明
与原版共用，剩余源按 (闭度数, ID) 归并去重。每行边界是已扫描最后一名的
全局排名加一。两端都覆盖的关系由较早源负责。正记录数限于 min(4,mu-1)，
第 5 条触发整行溢出，该行的旧决定在后续阶段按需恢复。所有核心资格
确定后，建立核心倒排视图，消费核心正记录、合并见证星形前缀，然后处理
剩余核心对。归属从非核心端补查，按最终社区去重输出。角色使用完整元路径
邻接。动态同根区间、带权压缩和按社区省略判定留待后续独立消融。

## 数据解读

- online_compute_ms 包含因子准备、全部查询及查询对象的初始化和释放。
  query_call_ms 是其中的查询部分。online_with_output_ms 包含加载和写出。
  elapsed_s 是含进程开销的外部时间。speedup_vs_prefix 为 Prefix 在线计算
  时间除以当前版本时间。单轮结果用于探索。离线准备由原实验承担。
- V2 内部用 order_ms、block_discovery_ms、qualification_ms、connection_ms、
  membership_ms、role_ms 分别表示排序及度数范围、块证明、剩余资格判定、
  核心视图构造及连接、非核心归属、角色恢复。旧版 core_ms 包含资格和连接，
  V2 的 core_ms 仅对应 connection_ms。跨版本优先比较 online_compute_ms
  和 query_call_ms。嵌套计时不能重复求和。
- pair_decisions 为 V2 三阶段判定次数之和，含公共邻居门槛不超过 2 的直接接受。
  exact_similarity_checks 只计发给自适应判定器的请求，内部可能命中缓存。
  cut_skipped 按倒排位置计，仅统计定向和星形跳过之后由扫描边界省掉的条目。
  incoming_decisions、covered_pairs、same_component 是各阶段去重后的候选计数。
  witness_entries_read 是见证计数中真实读取的倒排条目数。
- certificate_bytes 是旧版全局边证书表分配量。V2 分列 positive_bytes、
  boundary_bytes、order_bytes、core_view_bytes，peak_saved 是正记录峰值条数。
  这些仅为部分数组容量。max_rss_kb 用于比较整体进程峰值内存。
  本轮 V2 要求 spilled_rows、rechecks、certificate_entries 及 certificate_bytes
  均为零。逐对追踪仅用于合成小图，真实数据查询不分配追踪表。
