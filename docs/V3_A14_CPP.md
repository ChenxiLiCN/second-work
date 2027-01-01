# A14　完整证书缩减与扩展查询的 C++ 验证

[证明与反例](V3_A14_RANGE.md) · [建表配置依据](V3_A13_CONFIRM_RESULTS.md) · [服务器脚本](../experiments/run_server_a14_range.py) · [本地独立对照](../experiments/test_a14_cpp.py)

## 服务器操作

将本轮修改的 src/index/A13Certificate.h、src/index/A13Certificate.cpp、src/tools/a13.cpp，以及新增的 experiments/run_server_a14_range.py、experiments/test_a14_cpp.py 同步到已有项目。沿用上次服务器的工程和 majority_v1 中的 BRI。无需准备旧的 .a13 文件。

~~~bash
cd ~/Desktop/second-work
python3 -B experiments/run_server_a14_range.py
~~~

脚本默认单进程依次处理 IMDB Large、Foursquare、Yelp，构建目录 build-linux-a14-range。编译默认并行度为 2。可用 A13_DATASET=imdb_large 限制单图，A13_CASES 指定与上轮相同格式的自定义输入，SOURCE_RUN 指定已有 majority_v1 目录，LIMIT_SECONDS 设置每个数据进程超时，默认 7200 秒。

只需回传终端最后 Send this archive 指向的 server-results/*-a14-range-*.tar.gz。失败也会尽量归档。每图的 m5.a13、m4.a13、replay.a13 保留在本次独立结果目录，便于后续复用，不打入压缩包。旧实验目录不改动。

默认三图成功时 status.json 应有 all_passed=true、validated_datasets=3、full_builds=6、replays=3、queries=60、comparisons=12。单图依次为 true、1、2、1、20、4。失败时根目录计数仅含已验证通过的整图，具体故障查 errors 和图目录下的日志。

## 核对内容

1. 每图同一条路径各做一次 M=5 和 M=4 完整建表，固定 owner、grouped64，图之间交替先建哪种容量。若存在同输入 BRI 与路径的历史完整运行记录，复核 M=5 指纹。
2. 独立进程仅读入新建的 M=5 文件，将保留边重新送入容量 4 的相同筛选器，沿用原始成员、闭度、共同人数和普通见证。检查结果与从原图建出的 M=4 文件 SHA-256 相同。边数差乘 12 必须等于文件字节差。缩减从已有 M=5 文件开始计时，首次建表成本另计。
3. μ=5 比较 A5 no_endpoint、标准 M=5 查询和缩减表的扩展查询。μ=6 比较 A5-1024 和 M=5 扩展查询。后两种扩展均不提供回退文件，确认实际命中。逐参数检查聚类与角色文件的哈希，在有历史主参数参考时也核验其一致性。
4. 每图主 ε 做三轮，另一个 ε 做一轮，依次轮换执行顺序。IMDB Large 和 Foursquare 主 ε=0.5，Yelp 主 ε=0.9。另一个 ε 分别取 0.9、0.9、0.5。每张图 20 次查询。三轮只能缓解顺序影响，尤其 μ=6 的两种算法无法在三轮里完全平衡先后。

builds.tsv 给出直接建表和缩减的时间、索引字节数、峰值内存及指纹。queries.tsv 给出每次查询的轮次、位置、结果指纹和时间。summary.tsv 按图及参数报告加载、在线计算、含输出耗时和内存的中位数。直接建表和缩减各只有一次测量，优先看正确性和空间，时间用于探索。

## 单独调用

~~~bash
a13 shrink complete5.a13 4 reduced4.a13
a13 query-plus reduced4.a13 PATH 0.5 5 OUTPUT
a13 query-plus complete5.a13 PATH 0.5 6 OUTPUT
~~~

以上示意中的 PATH 替换为匹配证书的元路径名称，OUTPUT 为输出目录。新命令要求完整 A13 短名单加残余最大生成森林，文件 v1 本身无法证明生成过程，不能使用提前剪枝的试验表。shrink 只写新文件，要求目标容量至少 2 且严格小于原容量。query-plus 仅放宽一档。路径不匹配或 μ 超出 M+1 时，若末尾附加匹配的 BRI 则按原规则回退，否则退出报错。原 query 仍只允许 μ≤M。更大 μ 的局部复核保留在 Python 研究模型中。

## 本地核验

Windows Release 构建。230 组配对合成输入均完成两次完整建表和一次缩减，缩减文件逐字节相同。在 ε=0.5 和 0.9 下分别运行 M=4 查 μ=5、M=5 查 μ=6，920 次 C++ 查询均与显式投影的核心、归属和角色一致。另检查完全图、孤立点、加权类、路径不匹配、损坏文件、覆盖拒绝和越界回退。小图实测服务器脚本的执行、归档、历史指纹及错误拒绝流程，Linux 编译和时间采集部分在 Windows 测试中用本地二进制和计量替身代替。

~~~powershell
$env:A14_BIN_DIR=(Resolve-Path build-mingw/bin).Path
$env:A14_CPP_ALL='1'
python -B -m unittest discover -s experiments -p test_a14_cpp.py -v
~~~
