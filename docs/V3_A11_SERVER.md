# A11 延迟判定服务器诊断

[理论与名单边界](V3_A11_RESIDUAL.md) · [诊断程序](../src/tools/diagnose_v3a11.cpp) · [暂存状态](../src/scan/DeferredAudit.h) · [有序扫描](../src/scan/OrderedScan.cpp) · [运行脚本](../experiments/run_server_v3a11.py) · [核验](../experiments/test_server_v3a11.py) · [本地计数](V3_A11_CPP_COUNTS.csv)

## 1. 运行与回传

在 Linux 项目根目录使用原来的 majority_v1 参考目录及三份 base.bri。脚本会自动查找并复核指纹，必要时可用 SOURCE_RUN 指向保留了原始索引的运行目录。同步时也需要此前的 Python 模型 experiments/v3a11_deferred.py 及其依赖。

~~~bash
cd ~/Desktop/second-work
python3 -B experiments/run_server_v3a11.py
~~~

依赖与 A10 相同。默认使用 build-linux-a11-audit，BUILD_JOBS=2，LIMIT_SECONDS=7200 为单进程运行上限。脚本先构建和做快速回归。每张图启动原版控制和独立诊断各一次，诊断在同一个 FLI 上依次做五轮完整查询。各轮的资格、连接、归属与角色恢复独立执行，缓存及游标从空状态开始。数据进程顺序运行。脚本不改写旧索引。

回传最后一行 Send this archive 给出的 server-results/*-a11-audit-*.tar.gz。若失败也会尽可能打包日志。正常情况下 status.json 中 all_passed 为 true，validated_datasets 为 3，validated_rows 为 15，flow_rows 为 225。

## 2. 五种调度

同一批 Yelp、IMDB Large 和 Foursquare，路径及阈值分别为 U-R-B-R-U / 0.9、movie-actor-movie / 0.5、user-venue-user / 0.5。均为 μ=5 含自身，原邻域缓存 32 MiB，保留 A5-1024 no_endpoint 的前置规则。

| 模式 | 可暂存的对端 | 何时激活源 |
|---|---|---|
| fixed | 无 | 原流程 |
| noncore | 已确定非核心 | 暂存前 |
| all | 任意对端 | 暂存前 |
| lazy | 任意对端 | 确实需要判定时 |
| pending | 身份未定或已确定非核心 | 确实需要判定时 |

只在原静态判据和位图均未决定时尝试暂存。已知票数含自身，若加上当前未决名单和新请求仍少于 5 票，可以先不求交。收到新正票后若达到可能成为核心的门槛，从后进先出的暂存栈补查。同行只保留必要的阈值和缺失预算，原源见证标记仍有效。行末有未决项的源必为非核心。

行末两端都非核心时，无需为核心资格、连通或归属继续查这一对。跨行只保留右端 ID，每行最多三个。若较晚的端点反向遇到该对，先移除原名单里的例外，再用新方向的证据处理。仍未解决的点对在普通归属扫描后、角色恢复前逐一处理，包括已穷尽的源。若对端已是非核心，或其核心分量已经在归属中，可跳过。计算角色仍使用全部真实邻接。

## 3. 结果解读

- trace.tsv 记录 fixed 控制工作量、输入规模和两个进程的峰值常驻内存。诊断版维护核对点对的记录，额外占用内存。轨迹本身不参与调度，也不放进压缩包。
- runs.tsv 每图五行。requests、prefix_reads、full、stream_entries、q_activations、q_generated 只统计资格阶段的后端请求、前缀、完整检查、流式读取、激活次数与完整行构造读量。qualify_checks 包含进入前置判断后被暂存的尝试，不能等同于实际求交。all_ 开头的各项覆盖全程。all_posting_entries 统计有序表中的候选访问，包括重复投递。saved_ 列取 fixed 减实际执行量，负值表示增加。
- queued = released + discard_nn + retained。暂存事件分别流向同行补查、两端已知非核心和跨行保留。retained = transferred + late_nn + same_label + late_check。转交后可以再次暂存，事件次数不等于不同点对数。late_check 包含前置检查，late_backend 是其中真正进入后端的次数。late_yes 是新增归属的正判次数。
- peak_slots 不能超过 3。exception_bytes 是当前实现为跨行例外单独分配的 ID 有效载荷，每顶点 12 字节，fixed 为零。ledger_bytes 是该轮用于核对无序点对的记录容量。进程还持有 fixed 的参考记录和输出，不能把诊断进程峰值当作生产算法增量空间。
- flow.tsv 按无序点对把 fixed 与各模式实际进入后端的请求配对。行列分别为 old_stage 和 new_stage，取值 qualify、connect、border、absent。absent 表示未进入精确后端，仍可能经过候选生成或静态判断。每模式 15 个格子，排除两侧均缺失的格子。正例数以存在的一侧为准，两侧都存在时强制核对答案。old_prefix 等列为当次请求推进的读量，受共享游标影响。
- removed_pairs 统计从全程后端消失的原请求，added_pairs 统计新出现的后端请求。两者之差必须等于 saved_all_requests。qualify 转到 border 表示工作推迟，不能计入消失的请求。先检查这一转移，再看全程前缀、流式、完整行构造和完整回退有无反弹。

独立目标启用 HINSCAN_A11_AUDIT，正常查询目标不开启。此诊断包含五次扫描、轨迹排序和配对核查，不用来直接计算加速比。新调度允许改变候选顺序、缓存压力和总请求数。每轮必须与 fixed 的核心、分量、每个顶点的全部非核心归属和角色一致，并检查单轮后端没有重复的无序点对。原版控制和诊断 fixed 都要与历史参考输出哈希相符。

## 4. 本地核验

Windows MinGW Release 编译。快速回归覆盖孤立点、重复关系、稠密行、长路径、错误计数拒绝、转交、同分量跳过和延迟补查。归档测试使用真实本地程序与模拟 Linux 计量包装。扩展测试对 456 组常规输入和 4 组规模对照分别运行独立原版、32 MiB 诊断与零缓存诊断。所有聚类、归属和角色通过显式投影校验。五种模式、两种缓存、18 个分组的暂存与恢复事件都与独立 Python 模型一致，共 180 行。

| 样本及缓存 | 模式 | 全程后端请求 | 全程前缀 | 全程流式 | 完整行构造读取 |
|---|---|---:|---:|---:|---:|
| 常规，32 MiB | fixed | 23,040 | 0 | 0 | 1,370,954 |
| 常规，32 MiB | pending | 22,942 | 0 | 0 | 1,368,328 |
| 规模，32 MiB | fixed | 908 | 0 | 0 | 71,696 |
| 规模，32 MiB | pending | 417 | 0 | 0 | 16,716 |
| 常规，零缓存 | fixed | 23,040 | 2,773,172 | 2,153,766 | 1,338,354 |
| 常规，零缓存 | pending | 22,942 | 2,770,900 | 2,151,417 | 1,336,221 |
| 规模，零缓存 | fixed | 908 | 35,712 | 7,118 | 40,141 |
| 规模，零缓存 | pending | 417 | 8,665 | 2,688 | 8,326 |

小图正常缓存下未触发前缀与流式路径。零缓存只为本地强制覆盖相关分支，服务器真实数据仍用 32 MiB。设置 A11_BIN_DIR 为本地构建产物的 bin 目录，按需设置 A11_CPP_CSV 指定扩展批次计数表，再执行

~~~bash
python3 -B -m unittest discover -s experiments -p test_server_v3a11.py -v
~~~
