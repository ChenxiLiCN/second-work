# A13 完整离线构建、在线聚类与服务器对照

[多参数证明](V3_A13_CERTIFICATE.md) · [布局诊断](V3_A13_SERVER_RESULTS.md) · [证书实现](../src/index/A13Certificate.cpp) · [命令行入口](../src/tools/a13.cpp) · [服务器脚本](../experiments/run_server_a13_full.py) · [模式建库脚本](../experiments/a13_catalog.py) · [验证程序](../experiments/test_a13_full.py) · [本地计数](V3_A13_FULL_COUNTS.csv)

## 1. 运行完整对照

将项目同步到 Linux 服务器。需要支持无符号 128 位整数的 64 位 g++、CMake、Python 3.10 或更新版本、timeout 和 /usr/bin/time。保留原 majority_v1 的三份 BRI 与参考结果。如需指定目录可设置 SOURCE_RUN。

~~~bash
cd ~/Desktop/second-work
python3 -B experiments/run_server_a13_full.py
~~~

默认按 IMDB Large、Foursquare、Yelp 的顺序运行。每图针对该图既定的实验路径全量构建一次 owner 证书，M=5，不采样。检查基于图模式的计划是否包含实验路径，在 offline.tsv 中记录 planned。即使 planned 为假，指定路径对照仍会建表，不能将该结果计为自动覆盖收益。

如需先单独检验一张图，可改用

~~~bash
A13_DATASET=imdb_large python3 -B experiments/run_server_a13_full.py
~~~

每图比较 ε 为 0.5、0.9 与含自身 μ 为 2、3、4、5 的八种组合。自定义图若使用其他主阈值，第二阈值取 0.5。原实验参数作为主组合交替运行三轮，其他组合各一轮。每次启动新的查询进程，实际从磁盘加载证书。μ=5 采用 no_endpoint 作原版对照，其余参数用 A5-1024 原入口。每一组必须通过聚类结果和角色文件的双哈希核对。原三图主组合还须匹配历史参考。

默认 A13_HINSCAN=auto。在原三图且服务器已有 third_party/pscan 所需源码时，每个主组合另跑一次物化投影与上游 pSCAN，检查聚类哈希，pSCAN 的参数为其他邻居数 4。缺少源码时仍可完成 A5 与 A13 对照，只列历史复现时间。A13_HINSCAN=1 强制要求新复现，0 跳过。复现以相同 BRI 为输入，投影和 pSCAN 都计计算时间，不含读写。该复现没有完整角色计算，也不是官方 HINSCAN 程序。

**资源与输出。** 全量评分和 HINSCAN 复现都可能耗时较长。HINSCAN 复现会临时物化投影，Yelp 需要特别注意内存和临时磁盘。A13 本身采用分块生成，不持久化完整投影。默认 LIMIT_SECONDS=7200 是单个数据进程上限，BUILD_JOBS=2，构建目录为 build-linux-a13-full。A13_ROUNDS 可改主组合轮数，A13_PAIR_LIMIT 可限制每个视图的相邻类对数，0 为不限制。指定路径对照若超限会明确报告，避免把回退时间混入 A13。

结束后传回 Send this archive 指向的 server-results/*-a13-full-*.tar.gz。三图默认完整成功应有 validated_datasets=3、queries=60、comparisons=24、all_passed=true。每图证书 owner.a13 保留在运行目录的对应子目录，归档只含日志和表格，不含 BRI、证书、临时投影或完整结果。部分失败仍打包已完成的对照。每次运行新建目录。

- offline.tsv 给出类数、全量评分类对数、保护边、残余边、森林边、最终边数、实际索引字节、峰值内存和构建各部分时间。score_and_top_ms 包含分块评分与短名单维护，forest_ms 包含残余批次排序与合并。
- queries.tsv 给出每次的加载、在线计算、输出、进程耗时、峰值常驻内存及两份哈希。summary.tsv 按参数组分别取中位数。speedup_compute 为 A5 计算时间除以 A13 计算时间，speedup_total 为含加载与输出的时间比。只有主组合默认重复三次。
- break_even_compute 与 break_even_total 为同一路径、相同参数耗时假设下抵消新增证书构建的最少查询次数，分别采用纯计算和含读写口径。若 A13 单次没有更快则留空。两者都假定 BRI 已存在，未计其他路径的建库成本。不能把已覆盖路径的在线时间直接解释为无索引首次查询时间。
- fresh_hinscan_ms 为本轮复现，historical_hinscan_ms 为历史复现，分别报告。只对新复现计算 fresh_hinscan_speedup。可用 A13_CASES 引用 [原配置模板](../experiments/a12_cases.example.json) 测新图。新图默认以 A5 验证，未提供历史参考。

## 2. 证书内容和边界

- 输入为静态 BRI、已选择的一条对称路径、支持上限 M 和工作区布局。离线无需 ε。默认 owner，亦可选 raw 或 hybrid。共用 [A13 分块评分器](../src/index/A13Layout.h)，完整遍历所有不同相邻类对。没有启用上一轮临时森林删边。等价类合并后仍按原始人数投票。
- 短名单按精确平方分数排序，同分按邻居类 ID 降序。一次强邻居加入可能同时挤掉几个轻邻居。最后一端放弃保护一条边时才发给森林。残余边累计 g 条或到流尾就执行一次排序，和旧森林按权归并并执行 Kruskal。所有分数比较用整数交叉相乘，未使用浮点截断。
- 文件保存路径、M、每个顶点的类号、每类原始闭度、去重后的保护边与残余森林边、恢复角色用的原始见证类表。单类表不能为未归属点带来其他社区，故可省略。每条边由两个 32 位类号和共同人数构成。度数与交集以原投影为准，不从删边后的图重新推算。
- 当前小端格式文件大小等于 64 字节固定开销加路径字节、每顶点 4 字节、每类 4 字节、每保留边 12 字节及角色表字节。role_bytes 包含每张保留表的长度与类 ID。先写 .partial 再重命名，不覆盖既有证书。加载时检查格式、长度、完整性校验值、端点范围及角色表。校验值仅用于发现意外损坏。
- 命中后不读 BRI。在线筛边累计票数，合并核心，恢复边界全部归属，再按普通见证表汇总邻居触及的不同社区并展开到原始顶点。核心社区标签使用最小原始 ID。支持任意符合现有十进制解析器的 0 < ε ≤ 1，及 2 ≤ μ ≤ M。图更新后必须重建。直接命令使用指定证书对应的图快照，裸文件接口不会自动识别另一张同名路径的图。

## 3. 单独构建与复用

以下路径需换成自己的输入和输出。查询第三个参数为建表时完全相同的路径字符串。未命中路径、证书不存在或 μ 超限时，可给出最后一个 BRI 参数转入 A5。损坏证书直接报错。

~~~bash
BIN=build-linux-a13-full/bin/a13
"$BIN" build /path/to/base.bri movie-actor-movie 5 owner imdb.a13
"$BIN" query imdb.a13 movie-actor-movie 0.5 5 output1
"$BIN" query imdb.a13 movie-actor-movie 0.9 3 output2
"$BIN" query imdb.a13 movie-actor-movie 0.5 6 output3 /path/to/base.bri
~~~

## 4. 仅从图和模式选择覆盖路径

先用 plan 查看路径和半路径展开规模。模式建库会对每个非空有向关系生成二跳往返，并选择至多一个展开实例数不超过原关系边数的非返回四跳往返。对每个视图去重后若相邻类对数超过建库预算则标记回退，未超过才全量评分。预算只限制评分前发现的相邻类对数量，不限制准备 FLI 和类闭度的成本。请选择空目录。建库会处理多条路径，可能远比单条实验昂贵。

~~~bash
"$BIN" plan /path/to/base.bri
python3 -B experiments/a13_catalog.py --binary "$BIN" build /path/to/base.bri catalog --maximum 5 --pair-limit 50000000
python3 -B experiments/a13_catalog.py --binary "$BIN" query catalog movie-actor-movie 0.5 5 output
~~~

目录模式绑定 BRI 文件指纹和证书指纹，命中时检查证书，未命中时核对 BRI。脚本校验时间不在单证书 C++ 计时内。更长路径的等价缩短仍是独立 Python 证明模型，本版未自动应用，未覆盖时用原算法。

## 5. 本地验证

Windows MinGW Release。独立构建 230 份合成输入，每份证书由不同查询进程加载八次，1,840 次查询均与完整投影参照一致。另核对 Python 证书中的无向边和共同人数。按组汇总见本地计数表。

| 输入 | 构建次数 | 相邻类对 | 保护边 | 森林边 | 最终边 | 证书累计字节 |
|---|---:|---:|---:|---:|---:|---:|
| 常规合成图 | 228 | 189,029 | 21,637 | 6,500 | 28,137 | 623,592 |
| 规模对照 | 2 | 75,605 | 6,345 | 2,302 | 8,647 | 166,878 |

专项测试覆盖三种工作区布局的证书字节一致性、等价类权重、多批残余归并、非核心绕路、临界小数、孤立点、长路径、多重归属、仅经边界点达到的 hub、索引损坏、预算限制和回退。默认三图入口及自定义入口以真实本地程序和模拟 Linux 计量包装核对，小图另运行上游 pSCAN 聚类核验。尚没有真实图的完整 A13 构建和查询时间。
