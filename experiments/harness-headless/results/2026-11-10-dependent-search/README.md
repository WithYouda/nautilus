# N03 显式来源的一次新观测

2026-11-10，在隔离 App 中使用真实 DeepSeek Flash、adapter 16 和搜索说明 v4，运行原先冻结的 [N03 勘误题](../../evaluation/n03-erratum-suite.json)一次。题面、搜索预算、90 秒上限、搜索 HTTP 语料和原严格评分未改；题面 SHA-256 为 `6802fdd4eb1c2f1e0d1db6a53ed69a57328db5e3b11157b56d24734bf0f053ea`。试用目录只用于在内存中读取提供方配置，聊天和搜索在新的临时库执行。

[完整结果](erratum-v4.json)的严格 N03 分为 **1**，七项原检查均通过。模型第一步找到 RFC Editor 整合页，第二步读取该页，第三步检索验证通知时主动填写第二步实际条目的 `source_ref` 和原词 `source_term="7600"`；宿主校验通过。第四步读取通知页，最终回答包含 EID 7600、2026 年 5 月 28 日和两个来源链接。四次公开搜索/读取请求均未携带本机来源字段或编号。

主任务 11.200 秒、5 次回答模型请求，另有 2 次辅助请求。模型用量为输入 12,408、输出 718、缓存输入 7,552 token，实际金额未知。只运行这一次，没有为提高分数重试；[旧题两次失败及旧勘误题显式来源失败](../2026-11-08-public-search/README.md)继续保留。单次成功不能证明重复成功率或整体速度提升；本题使用冻结公开响应，不评估在线索引和真实网络质量，也没有新增手机试验。

本次只在新搜索说明 v4 中明确依赖查询何时必须填写两个字段，并给出通用参数示例。v3 工具说明保持原文；独立查询仍省略字段并可并行，依赖关系不由宿主猜测。原预算、授权和来源校验沿用。工程定向检查为 `test_search_toolset.py -k 'dependency_guidance or dependent_search'`，2 项通过，覆盖旧说明冻结、独立查询参数以及既有来源先后、原词和外发边界。首次命令未设置 `PYTHONPATH`，在收集阶段失败；设置 `PYTHONPATH=backend` 后通过，未产生模型调用。

复现入口（会调用一次真实模型，不是离线回放）：

```sh
PYTHONPATH=backend .venv/bin/python experiments/harness-headless/evaluation/public_search_trial.py --suite n03-erratum-suite.json --desktop-trial tmp/nautilus-trial-20260919 --node /home/kingdom/.nvm/versions/node/v24.21.0/bin/node
```
