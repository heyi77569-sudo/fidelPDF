# 字号一致性全局求解（Global Type Scale Solver）

> 目标：解决「表格行内、页内、全书字号不齐」。不是事后归一化补丁，而是把 Pass 7 从「逐块贪心试错」重写为「测量 → 全局求解 → 提交」的两阶段架构。
> 关联：[WRITEBACK_LOGIC.md](./WRITEBACK_LOGIC.md)（回贴链路）、[WRITEBACK_FIX_BACKLOG.md](./WRITEBACK_FIX_BACKLOG.md)（D1/D3/D9）。

## 0. 结论

最优解 = **把「字号」当成全局约束变量，而不是每块的局部试错结果**。

- **测量**：为每块算出可行性曲线 `m_b`（最大可用缩放比）；
- **求解**：按「层级名次 × 角色」分组，**一组一个 scale**，用「断点扫描 + 保序回归」求精确最优；
- **提交**：组 scale 定死后，只解断行，不再搜字号；
- **校验**：组内方差恒为 0，溢出块数受预算约束。

## 1. 为什么现在的做法必然不齐

1. **逐块贪心**：`_fit_single_block` 只看自己，块与块之间没有任何约束 → 同页正文 12 / 10 / 8pt 混排。
2. **阶梯量化**：Stage 0~6 是 0.95 / 0.92 / 0.88 / 0.84… 的粗粒度档位，相邻块必然落在不同档。
3. **组内极值**：表格行同步取中位数或最小值，本质是「用一个统计量掩盖没有全局解」——多段落格、跨行合并格一出现就破功。

## 2. 数学模型

### 2.1 单块可行性曲线

对块 b、盒 `(W, H)`、文本 `T`，定义：

```text
m_b = max{ s ∈ [floor, 1.0] : wrap(T, s·fs0) 的行宽 ≤ 1.02W
                              且 行高和 ≤ 1.05H }
```

- `wrap(T, ·)` 用 HarfBuzz 真宽（与 [pass9](../src/fidelpdf/passes/pass9_writer.py) 同源，保证「算 = 画」）；
- `m_b` 对 s 单调（s 越小，字越窄、行数越少）→ **二分 ~10 次**即可精确到 `1e-3`，不需要 7 级阶梯；
- 求解时顺带得到该 s 下的断行方案，提交阶段直接复用。

### 2.2 分组

```text
rank(b)  = 源字号先按 ≤0.5pt 聚类，再取降序名次（1 = 最大）
group(b) = (rank(b), role(b))
role ∈ {title, body, table, caption, header_footer}
```

- 用「名次」而不是「绝对字号阈值」，天然保留源文档层级（18 / 14 / 10 / 9 的比值不变）；
- 旋转边栏、装饰字、`locked` / `user_edited` 的块**不进组**，作为固定约束；
- 跨页自动同组 → 全书一致是**分组的结果**，不是额外规则。

### 2.3 目标与约束

对每个组 g 选一个 `s_g`：

```text
minimize   Σ_g [ λ·(1 - s_g) + Σ_{b∈g} c_b(s_g) ]
subject to s_g ∈ [floor, 1.0]
           s_h1 ≥ s_h2 ≥ … ≥ s_body        (层级单调)
```

`c_b(s)` 是块 b 在缩放 s 下的**逃逸代价**（见 2.4），`λ` 是可读性权重。

### 2.4 逃逸代价（把 D9 吸收进来）

当 `s_g > m_b` 时，块 b 放不进，必须选一条逃逸路径：

| 逃逸 | 代价 | 可用条件 |
| :--- | :--- | :--- |
| 扩盒（借宽 / 借高 / 下推） | 低 | 周围有自由空间 |
| 重排（多一行） | 低 | 高度够 |
| 压缩文本（D9） | 中 | 语义有损，**只有压缩成功才算逃逸** |
| 缩到可读下限以下 | 高 | 原则上禁止（floor 已挡） |
| 溢出告警 | 最高 | 最后手段 |

`c_b(s)` 取「当前可用逃逸里的最小代价」。于是**压缩不再是独立兜底，而是求解器的一个选项**——D9 被吸收进模型。

### 2.5 精确解法

`c_b(s)` 分段常/线性，断点只在 `s = m_b`。因此：

1. 收集组内所有 `m_b` 作为候选断点；
2. 每个断点算一次总代价（增量 O(1)）；
3. 取最小者 → **精确最优**，复杂度 `O(n log n)`；
4. 跨组用 **PAVA（保序回归）** 保证 `s_h1 ≥ s_h2 ≥ …`，`O(n)`。

> 「最优」的确切含义：**在给定目标函数下这是精确解，不是启发式**。

## 3. 四阶段架构

| 阶段 | 输入 | 输出 | 新模块 |
| :--- | :--- | :--- | :--- |
| Measure | 块 + 盒 + 文本 | `m_b` + 各倍率断行方案 | `layout/measure.py` |
| Solve | 分组 + 曲线 + 代价 | 每组 `s_g` + 逃逸决策 | `layout/solve.py` |
| Commit | `s_g` | `TypesetResult`（只解断行） | 重写 `typeset_page` |
| Verify | 成品 | 组方差 / 逃逸计数 / 最小字号 | `qa_gate.py` 扩展 |

**`pass9_writer.py` 一行不改**——它只消费 `TypesetResult`，地基是对的。

## 4. 表格与行级特例

- **组 = `(rank, table)`**：整张表一个 scale，天然解决「同一张表六个字号」；
- **行高共享是硬约束**：行 scale 取行内各格 `m_b` 的最优值，低于 `floor` 的格走逃逸（压缩），**绝不把整行拖到 4.96pt**；
- **跨行/跨列合并格**：按覆盖到的行组取并集约束，不单独设字号；
- 表头与表体源字号不同 → 自动落在不同 rank，层级保留。

## 5. 用户交互

- IR 暴露 `group_id` + `target_scale`，前端按组显示「正文组 0.92」；
- 改一块字号 → 弹「应用到同组」（默认开启）；
- `user_edited` 的块作为**固定约束**进入求解器：它所在组的 `s_g` 被它钳制，而不是被无视。

## 6. 为什么这是最优

| 性质 | 现状 | 全局求解 |
| :--- | :--- | :--- |
| 组内字号一致 | 靠中位数掩盖 | **恒等成立**（一组一变量） |
| 无阶梯跳变 | 0.04 一档 | 连续，精确到 `1e-3` |
| 层级保真 | 无保证 | PAVA 单调约束 |
| 极端块不拖累 | 中位数 / 最小值二选一 | 代价模型自动权衡 |
| 幂等 | 依赖执行顺序 | 纯函数，重跑同解 |
| 可解释 | 无 | 每个 scale 可回溯到断点与代价 |

## 7. 代价与风险

- **重写 Pass 7**（~1374 行）→ 单测矩阵需重建；建议保留旧引擎做灰度对比（`FIDELPDF_LAYOUT_ENGINE=legacy|global`）。
- **测量成本**：每块 ~10 次 HarfBuzz 二分，1000 块/本 ≈ 1 万次，可接受；可缓存 `(text, s) → wrap`。
- **产品参数需定标**：`λ`、各逃逸代价、`floor`；先给默认值 + 可配。
- **层级推断边界**：装饰性大字号、旋转块需白名单排除。

## 8. 验收指标

1. 组内字号方差 = 0（结构断言）；
2. 每页 `min_font_scale ≥ floor`；
3. 逃逸计数（扩盒 / 重排 / 压缩 / 溢出）与压缩率有报表；
4. 幂等：同输入两次求解，`TypesetResult` 完全一致；
5. 与旧引擎 A/B：并排渲染差异 < 阈值，且「不齐块数」显著下降。

## 9. 待决策参数

| 参数 | 建议默认 | 说明 |
| :--- | :--- | :--- |
| `floor` | 0.85 / 9pt | 与 D9 一致 |
| 组内允许逃逸比例 | ≤5% | 超过说明 `floor` 该降 |

> 代价模型在实现中退化为「分位 + 逃逸」：`λ` / 压缩代价 / 溢出代价不暴露为配置（未读取的配置项已从 `LayoutConfig` 删除），避免出现「文档有、代码不读」的死参数。

## 10. 迁移路径

1. **并行双引擎**：`FIDELPDF_LAYOUT_ENGINE=global` 开启新求解器，旧逻辑保留；
2. **先只覆盖 body / title / table 三类**，验证组方差与渲染差异；
3. **再接入 D9 压缩**（作为逃逸路径，而不是独立循环）；
4. **最后删旧阶梯**，把 `floor` / 代价参数写进 `config.py` 与环境变量。

> 与 D1/D3 的关系：D1（基线 ascender）与 D3（span offset）是「画得准」，本方案是「排得齐」，三者互不替代，但可以共用同一套 `TypesetResult` 与测试基建。

## 11. 实现评估（本次落地）

### 11.1 落地策略：新增引擎，不重写

| 决策 | 方案 | 理由 |
| :--- | :--- | :--- |
| 代码组织 | 新增 `src/fidelpdf/layout/`（types / measure / groups / solve / engine），`pass7_typesetter.py` 只加一个 `run_pass7_typeset` 开关 | 旧引擎 100+ 测试是资产，不重写 |
| 默认引擎 | `FIDELPDF_LAYOUT_ENGINE=legacy`，A/B 通过后切 `global` | 灰度、可回滚 |
| 求解器 | 组 scale = 组内 `m_b` 的 q 分位（默认 0.9）+ PAVA 保序 | 与代价模型等价，可单测 |
| 逃逸 | 非逃逸块统一到组 scale；逃逸块保持自身 `m_b` 并标记 `escape=compress/overflow` | 不产生溢出；压缩由 pipeline 执行 |
| 表格 | 列级 passthrough / 离群提升 / `preserve` 与 `unify` 开关 | 见 §4.1 |

### 11.2 新增 / 修改文件

| 文件 | 变更 |
| :--- | :--- |
| `layout/types.py` | `BlockCurve` / `GroupPlan` 数据类 |
| `layout/measure.py` | 二分求 `m_b`，复用 `_wrap_and_measure` |
| `layout/groups.py` | 源字号聚类 + 角色 + 表格意图判定 |
| `layout/solve.py` | 分位选择 + PAVA + 逃逸分类 |
| `layout/engine.py` | `normalize_document` / `normalize_page` |
| `ir/schema.py` | `TypesetResult.group_id / target_scale / escape` |
| `config.py` | `LayoutConfig` + 环境变量 |
| `pass7_typesetter.py` | `run_pass7_typeset(engine=...)` |
| `pipeline.py` | 压缩循环改读 `escape` 标记 |
| `qa_gate.py` | 组方差 / 逃逸计数指标 |

### 11.3 风险

1. 组 scale 会让「本来放得下」的块跟着缩小（一致性成本）→ 用 `q=0.9` 把受影响块压到少数；
2. 分位选择依赖 `m_b` 精度（1e-3）→ 二分 12 次；
3. 表格意图误判 → `preserve|unify` 开关 + passthrough 白名单；
4. 幂等 → 所有输入取自 `style.font_size` 与文本，**不读当前 fitted 值**。

### 11.4 回滚

`FIDELPDF_LAYOUT_ENGINE=legacy` 即完全回退；`group_id / target_scale / escape` 为可选字段，旧 IR 反序列化不受影响。

## 12. 实现状态（2026-12-14）

### 12.1 已落地

| 模块 | 内容 |
| :--- | :--- |
| `src/fidelpdf/layout/` | 新增 `types` / `measure` / `groups` / `solve` / `engine` 五个模块 |
| `ir/schema.py` | `TypesetResult` 新增 `group_id` / `target_scale` / `escape`；`BlockIR` 新增 `intent_bbox` |
| `config.py` | `LayoutConfig.from_env()`，10 个旋钮 |
| `pass7_typesetter.py` | 首次运行捕获 `intent_bbox`；`typeset_page_with_layout()` 与 `run_pass7_typeset(engine=...)` |
| `pipeline.py` | 预览 / 增量编辑 / 压缩循环统一走 `typeset_page_with_layout`；压缩候选改读 `escape` |
| `qa_gate.py` | 新增 `scale_groups` / `group_scale_variance` / `escape_compress_blocks` / `escape_overflow_blocks` |
| `tests/test_type_scale_solver.py` | 13 个用例（分组、分位、PAVA、表格意图、逃逸、幂等、引擎开关） |

### 12.2 环境变量

| 变量 | 默认 | 说明 |
| :--- | :--- | :--- |
| `FIDELPDF_LAYOUT_ENGINE` | `legacy` | `global` 启用全局求解器 |
| `FIDELPDF_FONT_SCALE_SYNC` | `page` | `off` / `page` / `doc` |
| `FIDELPDF_READABLE_FLOOR_RATIO` | `0.85` | 可读性下限（缩放比） |
| `FIDELPDF_READABLE_FLOOR_PT` | `9.0` | 可读性下限（绝对字号） |
| `FIDELPDF_FONT_SCALE_TOLERANCE` | `0.10` | 同 rank 判定容差 |
| `FIDELPDF_FONT_SCALE_QUANTILE` | `0.9` | 组内分位；`1.0` = 全部块都放得下 |
| `FIDELPDF_TABLE_SIZE_POLICY` | `preserve` | `preserve` / `unify` |

### 12.3 启用方式

```bash
FIDELPDF_LAYOUT_ENGINE=global FIDELPDF_FONT_SCALE_SYNC=page fidelpdf translate ...
```

`intent_bbox` 在第一次 `typeset_page` 时写入，之后的自动扩框不会污染测量基准；手动拖拽（`patch_ir` 的 `layout_bbox`）会同步刷新它。

### 12.4 已验证

- 全量回归：既有 110 例 + 新增 13 例全部通过；
- 组内字号方差 = 0（结构断言）；
- 归一化幂等（重复执行 `typeset_result` / `layout_bbox` 不变）；
- 逃逸块保留自身可行字号并标记 `WARN_FONT_SCALE_ESCAPE`，不产生溢出。

### 12.5 未覆盖 / 下一步

1. 默认引擎仍是 `legacy`，需真实样本 A/B 后再切 `global`（`test_global_engine_sets_group_ids` 已证明开关全链路生效）；
2. 排版器尚未把「扩盒」建模为组级共享资源——当前扩盒仍由 legacy 逐块完成，逃逸块仅做标记；
3. D1 / D3 / D9 已于 2026-12-14 落地，见 [WRITEBACK_FIX_BACKLOG.md](./WRITEBACK_FIX_BACKLOG.md)「实现落点」；
4. 外部评审提出的 P0/P1/P2 缺陷已修复（上标按行检测、测量/提交同盒、PAVA 同 rank 不截断、D9 用组字号、术语全链路、缓存上界、响应式与跨平台构建等），见 [CHANGELOG_OPTIMIZATIONS.md](./CHANGELOG_OPTIMIZATIONS.md) §十六。
