# A10 真实图选点与拆桶诊断

[理论](V3_A10_SELECTION.md) · [独立程序](../src/tools/diagnose_v3a10.cpp) · [服务器入口](../experiments/run_server_v3a10.py) · [本地测试](../experiments/test_server_v3a10.py) · [本地分组计数](V3_A10_CPP_COUNTS.csv)

## 1. 如何运行

将本轮修改及此前 A10 的 Python 验证文件一并同步到 Linux 项目。使用已有 majority_v1 运行目录和三份 base.bri。脚本沿用 A9 的输入定位和完整性检查，默认自动查找。若运行目录在别处，可用 SOURCE_RUN 指定保留索引和参考数据的原目录。仅有历史压缩包时无法还原索引。

~~~bash
cd ~/Desktop/second-work
python3 -B experiments/run_server_v3a10.py
~~~

需要 Python 3.10 或更新版本、CMake、支持 128 位整数的 g++、timeout 和 /usr/bin/time。默认构建目录为 build-linux-a10-audit，编译并行数 BUILD_JOBS=2，单个数据进程超时 LIMIT_SECONDS=7200。脚本不改写旧索引，构建后先做小图和打包检查，自动跳过本地扩展批次。

结束时看最后一行 Send this archive，将其指向的 server-results/*-a10-audit-*.tar.gz 传回。成功时 status.json 中 all_passed 为 true，validated_datasets 为 3，validated_rows 为 12，gap_rows 为 24。异常时也会尽量打包已有日志。

## 2. 对照和实际执行方式

沿用 Yelp 的 U-R-B-R-U，ε=0.9。IMDB Large 的 movie-actor-movie 和 Foursquare 的 user-venue-user，ε=0.5。三图均 μ=5，资格、连接和归属使用同一次查询的 32 MiB 邻域缓存。缓存预算不包含位图、轨迹、输出和 FLI。

每图启动两个数据进程。第一个执行原版 bri_query_ordered_a5_components no_endpoint。第二个诊断进程复用一份只读 FLI，依次执行以下四次完整有序聚类。每次从空缓存、新游标和新调度状态开始。

| 代号 | 在原 1024 位判据通过后追加的资格判定 |
|---|---|
| fixed | 不添加判据，记录每个原后端请求的端点、答案和读量 |
| degree | 按闭度降序选择精确 ID，同度按原始 ID 升序 |
| collision | 按桶内剩余冲突权重选精确 ID，平局按闭度和 ID |
| split | 按闭度将桶分成两侧，选择两侧闭度总和乘积最大的桶，各拆一次，只判负 |

实际对照预算为每行额外最多 64 位，小图限制为 min(64, floor(n/4))，可拆桶数不足时实际使用更少。探测点从原桶移到独立位置。精确位置相交人数加上共同表中的非探测点数量，可以证明接受。细分后的独占桶给出拒绝界。分裂一个桶最多增加一次单侧独占，故当负判差距超过可拆桶数时也可安全免查。后端原判据保留作为未决回退。连接和归属不调用新判据，但仍会受到资格阶段产生的缓存状态影响。

诊断目标独立编译，HINSCAN_A10_AUDIT 仅对 diagnose_v3a10 生效。fixed 逐项核对原版 11 个公共工作量指标，其他三种方案逐请求核对原后端入口的端点顺序及正负结果，并逐顶点核对核心标记、核心分量、全部非核心归属和角色。原版与诊断 fixed 的两份外部输出分别核对参考哈希。其他三次在内存中与 fixed 对比，不输出额外的聚类文件。服务器脚本还会复核每图的 BRI 指纹。

## 3. 回传数据怎么读

- trace.tsv 每图一行，含原版工作量、FLI 关联数、基础位图容量、诊断轨迹分配量和两个进程的峰值常驻内存。诊断进程保留参考结果和轨迹，峰值不能当成新增算法本身的内存开销。
- gaps.tsv 按实际原判定分正例和负例，answer 为 1 或 0。正例门槛为阈值减最大共同表长，负例门槛为原位图上界减阈值再加 1。区间 1–16、17–64、65–256、257 以上互斥。每种答案各自累计，前三行的 cumulative_requests 及相应读量分别给出 16、64、256 个独立探测点的逐对机会。最后一行累计等于该类全部请求。累计列不能跨区间相加。16 与 256 是门槛统计，仅 64 位实际运行。没有计算需要展开真实邻域的全图共享预算上界。
- runs.tsv 每图四行。requests 是共同的原后端请求总数。accepted 与 rejected 是新增正负判，remaining 是实际仍要交给后端的次数。prefix_reads、full、streams、stream_entries 是本方案在资格阶段实际发生的前缀读取、完整检查、流式次数和流式读取。
- credited_prefix 与 credited_stream 是被提前解决的点对在原版上对应的读量。saved_prefix_reads 与 saved_stream_entries 是 fixed 减去本方案实际读量。优先看后两列，允许出现负值。缓存压力改变可能使前缀、流式与普通行构造之间转移工作。all_prefix、all_stream、all_generated 覆盖全部阶段，另有激活、逐出和求交工作量。不要把资格与全阶段读量相加。
- select_ms、build_ms 记录诊断中选择和形成细分位图的时间。refined_bytes 包含整份细分位图、占用数和精确方案的表外人数数组，不含临时排序与映射空间。build_entries 和 build_or_words 记录形成倒排表掩码的关联数、向顶点行合并的字数。read_words 与 tag_checks 记录追加判定读取的位图字和共同见证检查。它们不能直接相减估算时间。
- 本轮为保证同一组请求可核对，保留原始 1024 位检查和第二套细分位图。生产实现可考虑替换原位图。诊断进程包含四轮查询、逐对校验与数据收集，没有测试端到端加速比，也没有重新运行 HINSCAN。

## 4. 本地验证与下一步判断

Windows MinGW Release 编译，原版对照和诊断通过小图、长路径、重复关系、孤立行、正判门槛 80 与 280、错误计数拒绝和模拟归档测试。扩展批次使用 456 组常规合成输入和 4 组规模对照，同时执行 32 MiB 与零缓存，分组表共 144 行。两种缓存配置下三个新方案的新增正负判均逐组匹配 Python 模型。零缓存只为本地覆盖流式及前缀路径。

| 输入与缓存 | fixed 前缀 | degree 前缀 | collision 前缀 | split 前缀 |
|---|---:|---:|---:|---:|
| 常规，32 MiB | 0 | 0 | 0 | 0 |
| 常规，零缓存 | 2,772,131 | 2,718,432 | 2,675,380 | 2,700,030 |
| 规模，32 MiB | 0 | 0 | 0 | 0 |
| 规模，零缓存 | 35,527 | 28,570 | 20,112 | 17,533 |

真实图先看预算门槛能覆盖多少高读量请求，再看实际保留下来的节省及全程工作量。若细分方案的收益仅是降低少量请求次数或把工作转到行构造，应暂缓正式接入。若有稳定读量优势，再独立实现单套位图并进行交错计时。

本地复核时设置 A10_BIN_DIR 指向构建的 bin 目录，再执行以下命令。可选 A10_CPP_CSV 指定扩展批次输出表。

~~~bash
python3 -B -m unittest discover -s experiments -p test_server_v3a10.py -v
~~~
