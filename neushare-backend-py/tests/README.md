# 测试说明

## 目录

| 路径 | 作用 |
|---|---|
| `contract/cases.py` | 147 个契约用例（84 端点全覆盖 + 负例/边界/写链路），声明式、可回放 |
| `contract/replay.py` | 回放引擎：登录三种身份、执行用例、捕获派生 ID |
| `contract/normalize.py` | 响应归一化：遮蔽 token/UUID/时间戳，但保留时间戳**样式** |
| `contract/diff.py` | 字段级差异（type / missing / extra / value / length / numberType） |
| `contract/test_contract.py` | pytest 入口：只读用例对比黄金基准 |
| `contract/golden/golden.json` | 黄金基准（由已下线的 Java 参考实现采集，**冻结不再重采**） |
| `contract/FINDINGS.md` | M0 比对结论与缺陷清单 |
| `contract/reports/` | 每次 diff 的 Markdown/JSON 报告（生成物，已 gitignore） |
| `test_tx_retry.py` | 死锁重试器的确定性单测（伪造 1213/1205，不连库） |
| `test_production_hardening.py` | 上线加固单测：迁移切分、JWT 吊销、限流窗口/锁定、上传上限、幂等回放（不连库/Redis） |
| `stress/` | 极端压测（并发/竞态/断网/暴力输入），**会改库**，见 `stress/README.md` |

## 运行

```bash
# 纯单测（不需要数据库，CI 的 backend job 跑这个）
.venv/Scripts/python.exe -m pytest tests -q --ignore=tests/contract

# 只读契约回归（CI 用；必须先灌种子数据）
CONTRACT_BASE_URL=http://127.0.0.1:8080 .venv/Scripts/python.exe -m pytest tests/contract -q

# 需要写用例时（必须指向可丢弃的数据库）
CONTRACT_BASE_URL=http://127.0.0.1:8082 CONTRACT_ALLOW_WRITES=1 \
    .venv/Scripts/python.exe -m pytest tests/contract -q

# 极端压测（会改库，跑完要重新灌种子）
.venv/Scripts/python.exe tests/stress/run_stress.py --scenario all
```

前提：被测数据库处于**种子态**。`/api/resource/detail/{id}` 会自增浏览量，
不重置数据库直接重跑会产生假差异。CI 里"每次跑前重新灌种子数据"即可。

> ⚠️ 契约回归会在 1 分钟内登录 3~4 次；登录限流阈值是「同账号 10 次/分钟」，
> 连续反复跑同一套用例时如果撞到 429，等一分钟后重试或清 Redis 的 `rl:login:*`。

## 采集基准

```bash
# 以当前 Python 后端为准重新基线化（会覆盖 golden.json，慎用）
.venv/Scripts/python.exe tools/capture_golden.py --base http://127.0.0.1:8080 --label python
```

> 原 Java(8081) vs Python(8082) 交错对拍工具 `tools/diff_backends.py` 已随 Java 后端下线删除。
> `golden.json` 现在的作用是**冻结的契约基准**：它保留了旧 Java 后端的真实响应形状
> （含几个"看起来是 bug、但被前端依赖"的行为），改代码时用它看守回归即可，不要为了好看去重采。

## 归一化约定（为什么字段被遮蔽）

- `token`：含签发时间，两边必然不同 → `<token>`
- 时间戳：新建行毫秒级不同 → 保留样式（`<timestamp:isoT>` / `<timestamp:space>`），样式差异算**真差异**
- 上传文件名：各自生成 UUID → `<uuid>`
- 逗号拼接的校验消息：Java 的违例集合无序，按集合比较（内容仍参与校验）
