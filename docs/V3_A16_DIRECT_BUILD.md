# A16 第二阶段　按实际建表总时间比较邻域缓存

[访问方法与选择界](V3_A16_DIRECT_ACCESS.md) · [第一阶段复核](V3_A16_REUSE_RESULTS.md) · [实现](../src/index/A16RowCache.h) · [运行脚本](../experiments/run_server_a16_direct.py) · [核对](../experiments/test_a16_direct.py) · [合成输入计数](V3_A16_DIRECT_COUNTS.csv)

## 服务器运行

同步 src/index/A13Layout.h、src/index/A13Certificate.cpp、src/index/A13Certificate.h、src/index/A16RowCache.h、src/tools/a13.cpp、experiments/run_server_a16_direct.py、experiments/test_a16_direct.py。沿用上一阶段项目，保留 A14 原始运行目录、BRI 及已有 A16 诊断结果。运行脚本调用原有 CMake 目标。

~~~bash
cd ~/Desktop/second-work
python3 -B experiments/run_server_a16_direct.py
~~~

默认三图各六种配置、三轮完整构建，共 54 次。每次写出后用主 ε 各查一次 μ=5 和 μ=6，共 108 次查询核验。建议在 tmux 中运行。每次只保留当前构建的临时证书，旧索引不变。回传最后 Send this archive 指向的 server-results/*-a16-direct-*.tar.gz 即可。默认成功时 status.json 中 all_passed 为 true，validated_datasets=3、builds=54、query_checks=108、variants=18。发生错误时也会尽量归档，根目录计数只含已完成的整图。

指定历史目录并只跑 Foursquare 一轮时可以使用下方命令。单图单轮仅用于快速核验。

~~~bash
A16_SOURCE=server-results/20270101-145359-a14-range-aicb2bqr A16_DATASET=foursquare A16_ROUNDS=1 python3 -B experiments/run_server_a16_direct.py
~~~

A16_SOURCE 仍指向 A14 的完整运行目录。自动检测 A16 第一阶段匹配记录用于核对静态选行，无需手动指向它。BRI 移动后可用 SOURCE_RUN 指定原 majority_v1 目录，单图时也可用 A16_BRI 指定文件。A16_ROUNDS 支持 1 至 6，默认 3。BUILD_DIR 默认为 build-linux-a16-direct，BUILD_JOBS 默认为 2，LIMIT_SECONDS 默认为 7200，每个数据进程单独计时。

## 配置与对照

仅实验入口启用缓存。原 a13 build 命令保持原有默认行为，原 query 和 query-plus 接口不变。所有版本均为同一条静态路径、owner、grouped64、M=5。五个缓存版本各用 64 MiB 的行数据与目录预算，未加入 A15 筛选。未改变 BRI 或证书格式。

| 配置 | 选行及命中后的处理 |
|---|---|
| off | 无缓存 grouped64，每个块内右端按原规则展开 |
| cache32 | 沿用第一阶段密度选行，32 位坐标，有短左行时完整恢复 |
| cache16 | 相同选行，16 位坐标，同样的恢复策略 |
| adaptive | 相同选行，按访问量选择二分、无清零位置表或整行恢复 |
| rank | 相同选行，在剩余空间内优先为原恢复字数最多的行增加目录，命中后直接查目录，其余行按 adaptive |
| benefit | 重新计算装入与命中访问成本，联合选择紧凑行和目录升级，命中时也可回退到代价更低的路径 |

上述配置都只缓存块外右行。所有缓存策略使用同一套预统计流程，按反向邻域枚举每行的有效块请求，最早源块为首次装入。预统计包含短左行的累计求交字数，额外遍历、排序、空间申请均计入总时间。只在缓存命中时切换访问方式，不降低应有的求交循环次数。按原类对顺序提交分数。

### 访问与内存

目录每类 8 字节，值与坐标分列连续分配。rank 和 benefit 的每份附加目录占 8×ceil(D/48)+4 字节，最后 4 字节保存紧凑行的起始位置。共用的位置表在使用时按 2D 字节计。cache_bytes 为驻留数组的有效字节数。原有工作区、预统计临时数组、分配器开销和程序其他内存另计，实际峰值以 max_rss_kb 为准。字坐标域超过 65,535 时紧凑模式会回退到 cache32，正式对照会报告回退并拒绝将其作为紧凑结果。

按字节估计的成本使用原推导中的访问界。benefit 对每行先扣 22z 字节的装入量，按各命中块的短左行请求数扣除访问开销，目录版另扣附加目录字节。正收益紧凑行按收益密度排序。若升级目录比先装紧凑行更划算，则同时保留整行带目录候选和空间不足时的紧凑候选。否则先考虑紧凑行，再按额外收益和目录空间考虑升级。同一行不会重复装入。这是贪心选择，未证明全局最优。实际排序、分支和内存延迟不由字节估算直接给出，均由实测计入总耗时。

## 判读结果

1. 首先核对同图 A14 历史 M=5 证书的 SHA-256、全部评分类对数与求交量、成员和森林统计。每次构建后均在独立进程加载，主 ε 下 μ=5 走 query、μ=6 走 query-plus，分别核对 A14 实验中同参数 A5 的聚类与角色哈希。本轮不重新测 A5 和 HINSCAN。
2. 四个固定选行版本的行集合指纹、命中数、读项减少量、短左行求交量及原恢复字数必须相同。若有同输入的第一阶段诊断目录，还核对 64 MiB 密度策略的选行数、装入字数、命中数、读项、直接命中和原恢复字数。benefit 单独考察。
3. builds.tsv 为逐轮记录，summary.tsv 为中位数、范围、峰值和同轮胜出次数。先看 build_total_ms，从加载 BRI 到写完证书，含规划与实际访问。cache_plan_ms 计额外规划，fill_ms 已含于 right_ms，intersection_ms 包含命中访问、位置表写入、恢复与清零。分项中位数不可直接相加。query 核验和文件哈希均在计时外。
4. 三轮按不同图轮换次序，每个版本在前、中、后各出现一次。共享服务器上还应看 child_cpu_ms、process_ms、同轮相对变化和峰值内存。child_cpu_ms 包含计量包装进程。只有总耗时稳定下降且额外内存可接受时，再考虑更改默认值。

## 本地核验

Windows Release 环境下，230 个配对合成输入使用 32 KiB 小预算，共 1,380 次真实建表。每个输入的五份缓存证书均与原 grouped64 逐字节相同。前四个缓存版本合计各命中 3,281 次，少读 152,140 项。cache32 和 cache16 各恢复 24,952 个字，adaptive 与 rank 在这批小输入中不需整行恢复。benefit 改变了选行，合计命中 3,859 次，少读 176,896 项。这批计数不能预测真实图的时间收益。

另用带权、空边、四跳、位置复用、48 字分段及多块输入对照显式聚类和角色。服务器编排使用真实小图二进制和模拟的 Linux 进程计量包装，验证轮换、归档、历史对照及错误拒绝。真实图 64 MiB 的表现仍需服务器测量。
