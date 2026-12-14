# arcloom-evals

在宿主外运行开发、验证和留出任务。由可信调用方持有环境工厂、判分器和可选策略，候选程序只能从允许的选项中选择。

**Python 3.9+** · [版本 0.1.2](pyproject.toml) · [源码](src/) · [ArcLoom](https://github.com/ArcLoomHQ/arcloom) · [Apache-2.0](LICENSE)

## 安装

将 [arcloom](https://github.com/ArcLoomHQ/arcloom) 与本仓库检出到同一级目录。在本仓库根目录激活虚拟环境。

```shell
python -m pip install ../arcloom .
```

## 快速开始

从独立评测记录汇总成败与已知用量。

```python
from arcloom_evals import summary

row = dict(passed=True, steps=2, tool_calls=1, tokens=0, missing_usage=2, elapsed_ms=1)
result = summary([row])
print(result["passed"], result["total"], result["missing_usage"])
```

预期输出

```text
1 1 2
```

## 使用说明

每个 Case 有唯一 Task、数据划分、可重建环境的上下文管理器、独立评分函数和修订号。运行前固定任务集、领域版本、重复次数、局部限制、树额度和候选清单。每题调用环境的 profile(option) 获取新的 Profile。环境与判分代码由可信评测方维护。修改数据或评分规则时同步更新 revision。保留可授权导出的合成判分证据。

develop 只返回开发集反馈。propose 在相同验证题上成对比较，严格提升且没有已通过的题退化才采纳。rollback 只接受已通过的版本。finalize 先冻结选择，再运行留出集基线和选中策略。再次选择会报错。搜索记录和留出成本分开保存，save 不覆盖已有报告。同进程 API 适合可信配置搜索，不能隔离任意第三方 Python 代码。

### 选版后的隔离验证

`experiment.shadow(cases, authorize=check)` 只接受已通过验证选版的候选和 `split="shadow"` 的独立题。按任务编号及归一化输入排除开发、验证、留出题。`check(parent, candidate, cases)` 必须在执行前明确批准。每次运行都由领域提供独立测试环境。父版本通过、候选失败时记录负例、禁用对应选项并回退。选项名应带不可变的来源版本，例如技能正文的 SHA-256。`finalize()` 独立保存 `shadows` 和 `disabled`，搜索成本与留出题分开。当前接口只用于隔离测试，无法自动隔离调用方提供的真实服务。

### 在相同位置注入故障

每个样本重新构造 `arcloom_evals.faults.Fault(kind, at=1)`，在单线程模拟环境中用 `invoke(operation)` 包装一次调用。`disconnect`、`rate_limit` 在发送前失败，`lost_receipt` 在模拟写入后丢弃结果，`duplicate` 调两次模拟接收端。`cancel` 需要 `control=`，`revoke` 需要 `revoke=` 回调。`failure_position(row)` 从逐题记录定位第一处错误，即使重试后通过也会保留。不要对有真实副作用的服务做这组实验。

## 测试与验证

```shell
python -m unittest discover -s tests -v
```

运行 [双领域示例](examples/compare.py) 时，另安装同级的 arcloom-shipping、arcloom-documents、arcloom-single-tool、arcloom-retry。执行 `python examples/compare.py`，两种领域都应从 1 道验证题正确提升到 2 道。数据是故意注入的瞬时故障，这项演示不代表在线模型效果。

## 许可证

本项目采用 [Apache License 2.0](LICENSE)，SPDX 标识为 `Apache-2.0`。
