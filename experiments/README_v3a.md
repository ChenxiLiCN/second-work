# V3-A 归并剪枝实验

在 Linux 服务器项目根目录执行：

~~~bash
python3 -B experiments/run_server_v3a.py
~~~

脚本使用原 majority_v1 实验目录的三份 base.bri、环境描述和参考哈希。
可通过 SOURCE_RUN 指定完整的原实验目录。默认配置会自动查找。依赖与
[有序 V2 实验](README_ordered_v2.md) 相同。服务器先编译、执行小图验证，
再在 Yelp、IMDB large 和 Foursquare 上依次各运行 V2、A1、A2 一次。
每次查询使用同一输入、相同的 ε 和包含自身的 μ=5，邻域缓存预算 32 MiB。
最终返回终端打印的 *-ordered-v3a-*.tar.gz。检查 status.json 中 all_passed
为 true、validated_runs 为 9。每组仅一次计时，后续需配对复测稳定性。

## 判定规则

候选按闭度数和 ID 归并。同一候选的所有共同见证会同时弹出。仅在核心资格
阶段使用归并界。其他阶段仍使用 V2 的确定性调度和精确判定。

- V2 原查询为对照。公共邻居阈值至多 2 时直接接受。
- A1 取共同见证的最大完整倒排表大小。达到阈值即可确认相似。
- A2 先使用 A1。每个非空因子行仅归属于其最长倒排表，等长时取最小见证 ID。
  令 s 为共同见证归属人数之和，r 为各端闭度减去其所有见证的归属人数之和。
  s 达标时接受，s 加两端 r 后仍严格小于阈值时拒绝。其他情况调用 Prefix。

## 汇总口径

- online_compute_ms 包含临时 FLI、归属摘要准备、全部聚类和对象释放；
  speedup_vs_v2 为同轮 V2 在线计算时间除以当前版本时间。elapsed_s 另含进程和读写。
- summary_ms、summary_bytes 是 A2 摘要构建时间和两组数组的分配量。摘要
  构建与 qualification_ms 分开计时，两者都已包含在 online_compute_ms。
- qualify_checks 是资格阶段的调度判定次数，qualify_predicates 是其中
  进入 Prefix 的次数。exact_similarity_checks 包含三个阶段的 Prefix 请求。
  posting_accepts、disjoint_accepts、disjoint_rejects 分别对应最大表接受、
  互斥下界额外接受、互斥上界拒绝，三项互斥，合计为 bypassed_predicates。
- 每组核对原始索引、输出结果与角色哈希，核对三版调度计数一致以及
  Prefix 请求降幅与剪枝计数相等。每对的调用次序仅在小图验证器中逐条比对。
  各版本的缓存状态与实际倒排读取可能变化。整体收益以同轮在线时间和峰值内存评估。
