# A5 与 A6 位图筛选的 C++ 对照实验

## 服务器运行

在 Linux 项目根目录执行

~~~bash
python3 -B experiments/run_server_v3a6.py
~~~

沿用 [A4-D 实验环境](README_v3a4.md)。脚本复用通过校验的 majority_v1 实验目录及其中的 base.bri 和参考哈希。默认在 server-results 下查找，原目录在别处时可将 SOURCE_RUN 设为该目录的绝对路径。仅有小型压缩包时无法从中复原 BRI。默认构建目录为 build-linux-ordered-v3a6，BUILD_JOBS 默认为 2，LIMIT_SECONDS 默认为每次查询 7200 秒。

脚本先编译，再执行 C++ 回归与小图命令行、打包测试。随后在 Yelp 的 U-R-B-R-U（ε=0.9）、IMDB large 的 movie-actor-movie（ε=0.5）、Foursquare 的 user-venue-user（ε=0.5）上依次运行下列六版。μ=5 含自身，邻域缓存预算 32 MiB。位图为额外的在线查询空间。每版每图运行一次。

| 标签 | 策略 |
|---|---|
| v3a4d | 原 A4-D，关闭位图 |
| v3a5_64 | 固定 64 位 |
| v3a5_256 | 固定 256 位 |
| v3a5_1024 | 固定 1024 位 |
| v3a6a | 按度数和 ε 在不建图、64、256、1024 位之间选择，保留细端独有桶 |
| v3a6b | A6-A 加四分区人数上界简版 |

运行完取回终端末行 Send this archive 指向的 server-results/*-ordered-v3a6-*.tar.gz。成功标准是 status.json 的 all_passed 为 true 且 validated_runs 为 18。失败时也会尝试打包已有日志，请保留压缩包。summary.tsv 只写入六版均通过校验的数据集。

## 执行位置与正确性

见 [推导](../docs/V3_A6_MULTIRESOLUTION_BOUNDS.md) 和 [合成验证](../docs/V3_A6_VALIDATION.md)。BRI 格式和离线流程不变。以完整 FLI 逐表构造压缩位图并取并集。基于目标点原始 ID 的固定整数映射取低位，所有宽度共享同一映射。该映射与之前 Python 报告中的随机分桶不同，逐对一致性测试使用与 C++ 完全相同的映射。

在 A4-D 原有直接判据之后、邻域激活和缓存查找之前执行位图判断。只有上界严格小于阈值时直接拒绝。此顺序可能省掉激活，也会检查部分原本可命中缓存的请求。原缓存压力策略和前缀算法保持不变。在连接与归属阶段不使用依赖完整共同表计数的跨端重复修正。缺少任一端的位图时回退到原判定，未分配位图的目标点仍计入其他邻域。μ 大于 5 时沿用 A4-D 及溢出恢复。

每版核对输出及角色哈希、调度计数、各阶段位图拒绝总数、实际缓存请求、嵌套位宽拒绝次数的单调性以及 A6-B 相对 A6-A 的拒绝次数。完整四项界与早停没有纳入本轮。

## 如何读数

- exact_similarity_checks 为进入邻域缓存的请求数。其与 mask_rejects 的和应等于 A4-D 的请求数。mask_tests 为实际位图比较，mask_skipped 为缺一端位图的请求。mask_mixed 为不同位宽的比较，三个阶段分别记录 mask_qualify_rejects、mask_connect_rejects、mask_border_rejects。
- mask_build_ms 包含位宽选择、分配和构造。mask_build_entries 统计置位所用的表项，mask_build_words 统计折叠、合并和占用统计的逻辑字数。mask_read_words 按两端读取的 64 位字计数，未计行头和分区元数据。mask_partition_updates 为额外的分区更新次数。
- mask_rows0、mask_rows64、mask_rows256、mask_rows1024 为各档行数。mask_total_bytes 是数据区和元数据分配字节之和。mask_partition_bytes 已包含于 mask_meta_bytes，A6-B 的四分区字段按目标点分配，包括未建图的行。固定版每行还保留占用位计数，自适应版另有偏移数组。summary_bytes 单列 A4-D 原有摘要。进程峰值使用 max_rss_kb。
- prefix_reads_saved_vs_v3a4d 和 full_checks_saved_vs_v3a4d 为前缀读取与回退求交净节省，允许为负。另看 activation_calls、adaptive_pair_bound_hits、adaptive_hits、adaptive_misses、adaptive_evictions、adaptive_streaming_entries 等缓存指标。
- online_compute_ms 包含临时 FLI、位图和所有查询阶段，排除 BRI 加载与输出。speedup_vs_v3a4d 是同轮 A4-D 在线时间除以本版时间。共享服务器上的单次比值只作参考。本轮不含 HINSCAN 计时。

## 可选的逐对照复核

在保留 Python A6 模型和六个可执行程序的机器上，可以将 V3A6_BIN_DIR 指向构建目录下的 bin，单独运行以下测试。服务器主脚本无需此可选步骤。

~~~bash
python3 -B -m unittest discover -s experiments -p test_v3a6_cpp.py -v
~~~

该测试对三张合成图使用两个阈值，核对六版聚类、全部社区归属和角色，并用相同的 ID 映射核对 C++ 与 Python 的分阶段拒绝数、位宽分布、读取量及分区更新数。
