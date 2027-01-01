# A15 第二阶段　跨组筛选工作量对照

[理论](V3_A15_CROSS_GROUP.md) · [服务器入口](../experiments/run_server_a15_cross.py) · [诊断程序](../src/tools/diagnose_a15_cross.cpp) · [独立核验](../experiments/test_a15_cross.py) · [合成计数](V3_A15_CROSS_COUNTS.csv)

## 运行与回传

同步本轮 CMakeLists.txt、src/tools/diagnose_a15_cross.cpp、experiments/run_server_a15_cross.py 和 experiments/test_a15_cross.py 至原项目。沿用 A13、A14 和 A15 第一阶段的工具与测试依赖，保留 A14 服务器原始目录及原 BRI。

~~~bash
cd ~/Desktop/second-work
python3 -B experiments/run_server_a15_cross.py
~~~

程序从 server-results 查找最近的成功 A14 三图运行目录，利用该轮 environment.json 定位 BRI，并按 input.json 核对其哈希。M=5 文件来自同一 A14 目录。默认依次处理三图，不修改原索引。结果位于 server-results/*-a15-cross-*。只回传终端最后 Send this archive 指向的 tar.gz。status.json 正常时 all_passed 为 true，validated_datasets、summary_rows、prep_rows 依次为 3、21、6。

如需指定本次 A14 目录、只测一图，可用下方命令。单图预期分别为 1、7、2。若原 BRI 已移动，另设 SOURCE_RUN 指向原 majority_v1 目录，或在单图模式用 A15_BRI 指定 base.bri 文件。脚本仍会核对历史指纹。默认编译目录 build-linux-a15-cross，每图超时 7200 秒，分别可用 BUILD_DIR、LIMIT_SECONDS 调整。

~~~bash
A15_SOURCE=server-results/20270101-145359-a14-range-aicb2bqr A15_DATASET=yelp python3 -B experiments/run_server_a15_cross.py
~~~

## 如何比较

每图只跑一次完整 grouped64 评分。先根据原始见证数据建立两档分组和判断用的位集合，再用完整评分核对直接得分及工作量。原调度按最长见证分组，块宽 64，类 ID 小的一端发起请求。组内按度排序只影响筛选规则。访存和求交计数始终按原物理调度计算。没有重建短名单和森林，没有生成新证书或执行在线聚类。

| 范围 | 处理方式 |
|---|---|
| base / baseline | 原 grouped64，所有类对均提交 |
| large | 只启用所属类数大于 64 的组，其他组保留原算法 |
| all | 启用所有至少两类的组 |

large 和 all 各有三种累积规则。inside 只用组内公共人数和星形替代路径。zero 加入同一见证表的外组类，直接判定零修正并安全省边。positive 再加入可用多数支持模式确定的非零修正，额外直接得到的精确分数仍须提交。符合原见证包含关系快捷判定的边不会重复计算求交收益。

**主表 summary.tsv**

- covered 为结构覆盖量。resolved 包含省略和直接得分。omitted 是可从原评分提交流中省去的类对。真正省去的求交次数为 resolved 减 contained_overlap。submissions 是剩余提交量。
- probes 是剩余非空字求交循环次数，local_pairs 和 external_pairs 是剩余块内和块外求交对数。right_builds 和 right_items 是剩余右行重建次数及其读取的编码表项数。saved_ 前缀为相对同图基线的减少量，pct 用对应基线作分母，基线为零时填零。
- 一个块外右端只有在该块中所有需要求交的请求都被消除时才省去一次重建。partial_builds、partial_items 是已消去部分请求但仍须重建的次数及其读项，已计入剩余成本，不计为收益。

**额外工作 preparation.tsv**

large 为超过 64 类的组，small 为 2 至 64 类的组，二者相加对应 all。support 是原见证表外的不同邻接项数。fringe_checks 统计检查外组候选字或二分查找的比较次数，fringe_hits 是命中的外组成员次数。inside_or、zero_or、dense_or 为相应位集合的按字写入次数，dense_add 为多数支持人数累加次数。pivot_tests、bridge_tests、fringe_centers、fringe_star_tests 分别记录分轮选边和跨组星形处理的检查量。mask_bytes 只含主矩阵和偏置数组的有效载荷，诊断限制为合计 512 MiB。总内存另见每图 audit.time。

每图 audit.log 记录共同预处理及完整核对耗时，包含一次额外的结构扫描。reference_audit_ms 含核对与分类逻辑。各策略共享预处理和完整评分，不能把诊断耗时当成某一方案建表时间，也不能直接相减不同种类的操作数。优先比较工作量是否减少，再决定是否针对候选策略做单独计时。

## 质量检查与本地结果

诊断逐对比对所有直接判定和省略边的共同人数，逐条检查 A14 已存边均未被省略。程序重新计算原块需求，核对 A14 的类对数、共同人数之和、包含关系、块内外求交量、求交循环、右行重建和读项。运行前后核对 M=5 与 BRI 指纹。上述检查尚不能替代后续完整新建证书与查询比对。

230 个本地配对合成输入共 1,610 行，逐行与独立 Python 显式邻域及块请求集合对照通过。以下按全部输入求和。

| 全部多类组 | 结构覆盖 | 可省提交 | 可省求交 | 剩余求交循环 | 剩余右行重建 | 剩余右行读项 | 部分消除仍需重建 |
|---|---:|---:|---:|---:|---:|---:|---:|
| baseline | 0 | 0 | 0 | 1,604,763 | 27,435 | 1,159,986 | 0 |
| inside | 60,717 | 4,010 | 12,568 | 1,546,215 | 27,376 | 1,159,373 | 113 |
| zero | 112,531 | 4,804 | 17,455 | 1,508,645 | 25,881 | 1,137,200 | 1,109 |
| positive | 112,531 | 4,804 | 17,775 | 1,508,155 | 25,881 | 1,137,200 | 1,126 |

最后一个分支在这批合成输入上比 zero 多省 320 次求交，但未再省掉任何右行。上述 230 组没有超过 64 类的所属组。另用 63、64、65、130 类的专门样本检查跨块、正修正、跨组删边和物理方向颠倒。还检查了空边图、四跳路径、历史哈希不匹配、原始记录损坏与归档。Windows 本地使用实际 C++ 二进制，服务器运行流程的 Linux 计量包装和编译入口用测试替身。实际三图结果待服务器验证。
