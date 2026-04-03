# 实验总结

## 1. 任务概览

本轮工作完成了四部分：

1. 实现并修复了高股息策略的选股与回测。
2. 将高股息与 3 个外部策略做了 15 组等权组合回测。
3. 在固定起始时间规则下，对 2-4 策略组合做了权重优化，分别以“夏普最大化”和“最大回撤最小化”为目标。
4. 对一个指定权重方案 `高股息 : etf轮动 : 中信 : 小市值 = 1 : 2 : 1 : 2` 做了单独回测。

## 1.1 复现方式

如果后续要再次回测，核心脚本如下：

- 高股息主回测：`scripts/quality_dividend_backtest.py`
- 多策略组合：`scripts/combine_strategy_portfolios.py`
- 15 组等权组合枚举：`scripts/enumerate_strategy_combinations.py`
- 权重优化：`scripts/optimize_strategy_weights.py`

### 高股息策略回测

命令：

```bash
python3 scripts/quality_dividend_backtest.py \
  --price-db market_data/market_data_merged.sqlite3 \
  --output-dir results/quality_dividend_merged
```

说明：

- 基本面数据来自 `高质量股息数据/` 与 `高质量股息数据_补列修复/`
- 行情数据来自 `market_data/market_data_merged.sqlite3`
- 选股逻辑已处理：
  - 动态列识别
  - 重复列去重
  - `今年/去年/年报/三季/中报` 等表头归一化
  - `20251031.xlsx` 的分红比例与缺失增长列修正

### 四策略等权 15 组组合回测

命令：

```bash
python3 scripts/enumerate_strategy_combinations.py \
  --output-dir results/strategy_combinations_mixed_start_v2
```

当前脚本内置的起始时间规则：

- 含 `高股息` 但不含 `etf轮动`：`2017-05-02`
- 含 `etf轮动`：`2018-01-02`
- 同时含 `高股息` 和 `etf轮动`：`2018-01-02`
- 不含这两者：`2017-01-03`

### 组合权重优化

夏普最大化：

```bash
python3 scripts/optimize_strategy_weights.py \
  --objective sharpe \
  --top-k 12 \
  --output-dir results/strategy_weight_optimization
```

最大回撤最小化：

```bash
python3 scripts/optimize_strategy_weights.py \
  --objective min_drawdown \
  --top-k 12 \
  --output-dir results/strategy_weight_optimization_min_drawdown
```

### 自定义权重组合

当前没有单独封装 CLI，但可以直接复用 `scripts/combine_strategy_portfolios.py` 的读取函数，或按我这次落盘的方式输出为净值 CSV。

## 1.2 数据来源

- 高股息策略净值：`results/quality_dividend_merged/portfolio_nav.csv`
- ETF 轮动：`高质量股息数据/etf轮动.xlsx`
- 中信策略：`高质量股息数据/中信.xlsx`
- 小市值策略：`高质量股息数据/小市值.xlsx`

这些外部策略文件均直接读取 `收益曲线` sheet 中的：

- `日期`
- `策略每日收益率`

## 2. 高股息策略单独回测

使用修正后的 `20251031.xlsx` 后，高股息策略最终回测结果为：

- 年化收益：21.13%
- 年化波动：18.73%
- 夏普：1.054
- 最大回撤：-24.59%
- 累计收益：405.87%

结果文件：

- `results/quality_dividend_merged/summary.json`
- `results/quality_dividend_merged/portfolio_nav.csv`

## 3. 四策略等权 15 组组合回测

最终采用的起始时间规则如下：

- 组合里含 `高股息` 但不含 `etf轮动`：从 `2017-05-02` 开始
- 组合里含 `etf轮动`：从 `2018-01-02` 开始
- 同时含 `高股息` 和 `etf轮动`：从 `2018-01-02` 开始
- 不含这两者：从 `2017-01-03` 开始

等权组合结果文件：

- `results/strategy_combinations_mixed_start_v2/combination_summary_pretty.csv`
- `results/strategy_combinations_mixed_start_v2/combination_summary.md`

### 3.1 关键结论

- 全部 15 组里，年化收益最高：`小市值`
  - 年化收益：57.84%
  - 夏普：1.799
  - 最大回撤：-27.38%

- 全部“组合”里，年化收益最高：`etf轮动 + 小市值`
  - 年化收益：52.10%
  - 夏普：2.149
  - 最大回撤：-14.95%

- 夏普最高：`etf轮动 + 小市值`
  - 夏普：2.149

- 最大回撤最小：`etf轮动 + 中信 + 小市值`
  - 最大回撤：-11.75%
  - 年化收益：41.77%
  - 夏普：2.129

- 若必须包含高股息，综合最优：`高股息 + etf轮动 + 小市值`
  - 年化收益：40.47%
  - 夏普：1.992
  - 最大回撤：-12.64%

### 3.2 四策略等权结果

`高股息 + etf轮动 + 中信 + 小市值`

- 年化收益：35.78%
- 年化波动：16.42%
- 夏普：1.947
- 最大回撤：-12.79%
- 累计收益：1020.90%

## 4. 夏普最大化权重优化

优化口径：

- 仅对 2-4 策略组合搜索
- 长仓、权重和为 1
- 粗搜 5%，细搜 1%
- 起始时间规则与上文一致

结果文件：

- `results/strategy_weight_optimization/optimized_weights_pretty.csv`
- `results/strategy_weight_optimization/top_sharpe_report.md`

### 4.1 夏普最优的几组方案

1. `etf轮动 + 中信 + 小市值`
   - 权重：36% / 16% / 48%
   - 年化收益：48.76%
   - 夏普：2.178
   - 最大回撤：-13.25%

2. `etf轮动 + 小市值`
   - 权重：44% / 56%
   - 年化收益：53.76%
   - 夏普：2.158
   - 最大回撤：-15.97%

3. `中信 + 小市值`
   - 权重：44% / 56%
   - 年化收益：42.46%
   - 夏普：1.943
   - 最大回撤：-17.87%

### 4.2 关于高股息的结论

在“纯夏普最大化”目标下，高股息在若干三策略/四策略组合中的最优权重被压到 0。

这意味着：

- 高股息在提升组合稳健性方面有效
- 但在提升“单位风险收益比”方面，不一定是最强贡献项

若必须保留高股息正权重，当前最有代表性的组合是：

- `高股息 + 小市值`
  - 权重：21% / 79%
  - 年化收益：49.49%
  - 夏普：1.819
  - 最大回撤：-22.30%

## 5. 最大回撤最小化权重优化

结果文件：

- `results/strategy_weight_optimization_min_drawdown/optimized_weights_pretty.csv`
- `results/strategy_weight_optimization_min_drawdown/top_sharpe_report.md`

### 5.1 最小回撤最优方案

1. `高股息 + etf轮动 + 中信 + 小市值`
   - 权重：20% / 33% / 28% / 19%
   - 年化收益：34.74%
   - 夏普：1.924
   - 最大回撤：-10.93%

2. `etf轮动 + 中信 + 小市值`
   - 权重：39% / 35% / 26%
   - 年化收益：39.51%
   - 夏普：2.075
   - 最大回撤：-11.68%

3. `高股息 + etf轮动 + 中信`
   - 权重：16% / 40% / 44%
   - 年化收益：27.85%
   - 夏普：1.594
   - 最大回撤：-12.07%

### 5.2 回撤优化的含义

与夏普优化不同，在“最小回撤”目标下，高股息在最优组合中保留了明显正权重。

这说明：

- 高股息对“压回撤”是有效的
- 高股息未必是“拉高夏普”的核心因子，但能改善持有体验

## 6. 自定义权重实验

指定组合：

- `高股息 : etf轮动 : 中信 : 小市值 = 1 : 2 : 1 : 2`
- 归一化权重：16.67% / 33.33% / 16.67% / 33.33%
- 因含 `etf轮动`，起始时间为 `2018-01-02`

结果：

- 年化收益：41.15%
- 年化波动：17.34%
- 夏普：2.076
- 最大回撤：-12.15%
- 累计收益：1422.95%

结果文件：

- `results/strategy_custom_weight_dividend_etf_zhongxin_smallcap_1212.csv`

这个结果优于四策略等权，并且回撤控制也更好。

## 7. 总结结论

### 7.1 如果目标是“追求最高收益”

优先看：

- `etf轮动 + 小市值`

### 7.2 如果目标是“追求最高夏普”

优先看：

- `etf轮动 + 中信 + 小市值`

### 7.3 如果目标是“追求最小回撤”

优先看：

- `高股息 + etf轮动 + 中信 + 小市值`
  - 权重：20% / 33% / 28% / 19%

### 7.4 如果要求“必须包含高股息且希望综合最优”

优先看：

- 等权口径：`高股息 + etf轮动 + 小市值`
- 回撤优先口径：`高股息 + etf轮动 + 中信 + 小市值`

### 7.5 当前建议

如果只选 1 个最终配置方向，建议分两类：

- 偏收益效率：`etf轮动 + 中信 + 小市值`
- 偏实盘体验：`高股息 + etf轮动 + 中信 + 小市值`

## 8. 图表输出

为了方便直观看各代表性组合的净值差异，额外生成了一张净值对比图：

- `results/representative_strategy_nav_comparison.svg`

图中包含 5 条代表性曲线：

- 高股息
- 四策略等权
- 三策略等权最优（`etf轮动 + 中信 + 小市值`）
- 四策略最小回撤权重
- 自定义权重 `1:2:1:2`

绘图时统一从 `2018-01-02` 开始截取，并将每条曲线在可见起点归一化为 `1.0`，这样更便于横向比较。

绘图脚本：

- `scripts/plot_nav_comparison_svg.py`

生成命令示例：

```bash
python3 scripts/plot_nav_comparison_svg.py \
  --title "Representative Strategy NAV Comparison" \
  --start-date 2018-01-02 \
  --output results/representative_strategy_nav_comparison.svg \
  --series "高股息=results/quality_dividend_merged/portfolio_nav.csv" \
  --series "四策略等权=results/strategy_combinations_mixed_start_v2/combo_navs/高股息_etf轮动_中信_小市值.csv" \
  --series "三策略等权最优(etf+中信+小市值)=results/strategy_combinations_mixed_start_v2/combo_navs/etf轮动_中信_小市值.csv" \
  --series "四策略最小回撤权重=results/strategy_min_drawdown_weight_dividend_etf_zhongxin_smallcap.csv" \
  --series "自定义1:2:1:2=results/strategy_custom_weight_dividend_etf_zhongxin_smallcap_1212.csv"
```

## 9. 高股息单策略基线修正与第一轮优化

本节只看高股息单策略，不涉及组合。

### 9.1 本轮新增内容

为避免在有偏回测上直接调参，本轮先修了高股息主回测：

- 修正了工作簿选择逻辑：优先选择信息覆盖更完整的文件；同分时优先 `高质量股息数据_补列修复/`
- 将换仓执行改为默认 `T+1`，避免“信号当日、开盘成交”的时点偏差
- 为主回测增加了两种选择模式：
  - `hard_filter`：严格硬筛
  - `score_top_n`：保留分红比例门槛后，对其余因子打分并选前 N
- 增加了诊断输出：
  - `diagnostic_report.md`
  - `diagnostic_summary.json`

新增脚本：

- 高股息主回测增强版：`scripts/quality_dividend_backtest.py`
- 第一轮高股息优化实验：`scripts/optimize_quality_dividend_strategy.py`

### 9.2 复现方式

修正后的严格基线：

```bash
python3 scripts/quality_dividend_backtest.py \
  --selection-mode hard_filter \
  --execution-lag-days 1 \
  --output-dir results/quality_dividend_optimization_round1/hard_filter_t1
```

第一轮优化实验：

```bash
python3 scripts/optimize_quality_dividend_strategy.py \
  --output-root results/quality_dividend_optimization_round1
```

### 9.3 修正后严格基线结果

结果目录：

- `results/quality_dividend_optimization_round1/hard_filter_t1/summary.json`
- `results/quality_dividend_optimization_round1/hard_filter_t1/diagnostic_report.md`

关键指标：

- 年化收益：21.78%
- 年化波动：20.84%
- 夏普：0.968
- 最大回撤：-27.52%
- 累计收益：429.12%

诊断结论：

- 平均每期入选：11.26 只
- 中位数：11 只
- 最少 / 最多：1 / 22
- 平均换手（以前一期持仓为基准）：74.78%
- 27 个换仓期中：
  - 使用 `高质量股息数据_补列修复/`：21 期
  - 回退到 `高质量股息数据/`：6 期

说明：

- 与旧版 `results/quality_dividend_merged/` 的口径相比，这版结果不宜直接视作“纯参数变化”
- 因为本轮同时修了数据文件选择、增长变化率口径和换仓执行时点

### 9.4 第一轮优化实验结果

汇总文件：

- `results/quality_dividend_optimization_round1/experiment_comparison.csv`
- `results/quality_dividend_optimization_round1/experiment_comparison.md`

本轮共比较 5 个版本：

1. `hard_filter_t1`
2. `score_top15_t1`
3. `score_top20_t1`
4. `score_top25_t1`
5. `score_top30_t1`

结果如下：

1. `hard_filter_t1`
   - 年化收益：21.78%
   - 夏普：0.968
   - 最大回撤：-27.52%
   - 平均持仓：11.26

2. `score_top30_t1`
   - 年化收益：19.13%
   - 夏普：0.954
   - 最大回撤：-24.04%
   - 平均持仓：29.96

3. `score_top25_t1`
   - 年化收益：17.75%
   - 夏普：0.901
   - 最大回撤：-24.60%
   - 平均持仓：25.00

4. `score_top20_t1`
   - 年化收益：17.27%
   - 夏普：0.889
   - 最大回撤：-25.44%
   - 平均持仓：20.00

5. `score_top15_t1`
   - 年化收益：16.17%
   - 夏普：0.831
   - 最大回撤：-25.22%
   - 平均持仓：15.00

### 9.5 第一轮优化结论

第一轮结果说明：

- 单纯把“硬筛”改成“打分 Top N”，并没有直接打败修正后的严格基线
- 从收益和夏普看，`hard_filter_t1` 仍然最好
- 从回撤看，`score_top30_t1` 最优，且持仓更分散
- `score_top30_t1` 可以视为一版“偏稳健”的候选策略

当前判断：

- 第一轮真正得到验证的，不是“放宽筛选就一定更好”
- 而是：
  - 严格硬筛仍有 alpha
  - 但它的持仓数偏少、换手偏高
  - 下一轮优化重点应该转向“降换手”和“再平衡缓冲区”，而不是继续单纯扩大持仓数

下一轮建议：

- 做持仓缓冲区 / band 机制，减少相邻换仓期的大幅替换
- 尝试“保留高分旧持仓，只替换明显掉队股票”
- 在加入交易成本后，重新比较 `hard_filter_t1` 与 `score_top30_t1`

## 10. 高股息单策略第二轮优化

### 10.1 目标

第二轮不再延续“高 ROE / 高增长”主驱动，而是按历史持仓分析结果，改成：

- 保留 `去年分红比例 > 30%`
- 保留三期股息率前 30%
- 将 `ROE` 改为中高区间约束，不再奖励过高 `ROE`
- 给营收增速和扣非增长加上上限，压低成长暴露
- 低波改为“只剔除最高波动一档”，不再强卡最低波
- 排序权重以股息率和分红比例为核心

### 10.2 数据可实现范围

本轮新增脚本：

- 第二轮主回测：`scripts/quality_dividend_round2_backtest.py`
- 第二轮实验汇总：`scripts/optimize_quality_dividend_round2.py`

当前数据可以实现：

- `去年分红比例 > 30%`
- `三期股息率都在前 30%`
- `8% <= ROE(TTM) <= 20%`
- `-5% <= ROE 环比 <= 15%`
- `营收增速 > 0` 且上限截尾
- 用 `扣非 EPS 同比增速` 作为当前可用的 `扣非净利润增速` 代理
- `price_volatility` / `roe_volatility` 只剔除最高 20%
- 排序使用：三期平均股息率、分红比例、波动率带状分数、PE 便宜度

当前数据无法实现：

- 过去 3 年股利稳定性
- 经营现金流 / 现金分红覆盖率

缺口说明见：

- `results/quality_dividend_optimization_round2/r2_core_top20/data_gap_report.md`

### 10.3 第二轮实验结果

汇总文件：

- `results/quality_dividend_optimization_round2/experiment_comparison.csv`
- `results/quality_dividend_optimization_round2/experiment_comparison.md`

本轮共比较 4 个版本：

1. `r2_core_top20`
2. `r2_core_top25`
3. `r2_relaxed_growth_top20`
4. `r2_relaxed_growth_top25`

结果如下：

1. `r2_core_top25`
   - 年化收益：18.47%
   - 夏普：0.950
   - 最大回撤：-22.98%
   - 平均持仓：24.89
   - 平均换手：58.17%

2. `r2_relaxed_growth_top25`
   - 年化收益：18.29%
   - 夏普：0.949
   - 最大回撤：-22.35%
   - 平均持仓：24.93
   - 平均换手：57.92%

3. `r2_relaxed_growth_top20`
   - 年化收益：18.56%
   - 夏普：0.942
   - 最大回撤：-24.85%
   - 平均持仓：20.00
   - 平均换手：59.42%

4. `r2_core_top20`
   - 年化收益：17.65%
   - 夏普：0.910
   - 最大回撤：-24.88%
   - 平均持仓：20.00
   - 平均换手：59.81%

第一轮严格基线 `hard_filter_t1` 作为参照：

- 年化收益：21.78%
- 夏普：0.968
- 最大回撤：-27.52%
- 平均持仓：11.26
- 平均换手：74.78%

### 10.4 第二轮结论

第二轮结果很清楚：

- 这套“高分红核心 + 中高 ROE + 成长截尾 + 只剔除最高波动”的方向是有效的
- 它显著降低了换手，并把平均持仓抬到了 20 到 25 只
- 相比 `hard_filter_t1`，最大回撤也有改善
- 但收益和夏普仍然没有超过第一轮严格基线

因此当前最合理的判断是：

- 第二轮逻辑更像一版“更稳、更可实盘化”的候选雏形
- 但还不是最终胜出的单策略版本
- 下一轮最值得做的，不是继续放宽因子，而是：
  - 加持仓缓冲区
  - 只替换明显掉队股票
  - 把“高股息排序”与“低换手再平衡”结合起来

## 11. 第二轮增强版：接入股利稳定性与红利覆盖率

### 11.1 数据接入

新增补充数据文件：

- `高质量股息数据/优化补充数据.xlsx`

本轮新增脚本：

- `scripts/quality_dividend_round2_plus_backtest.py`
- `scripts/optimize_quality_dividend_round2_plus.py`

本轮真正接入了 3 个新增字段：

- `每股股利（税前）`
- `经营活动产生的现金流量净额`
- `现金分红总额`

实现方式：

- 用最近 3 个可用年报的 `每股股利（税前）` 做股利稳定性
- 规则为：
  - 3 年不下降，或
  - 3 年内累计回撤不超过 5%
- 用 `经营活动产生的现金流量净额 / 现金分红总额` 做红利覆盖率

仍未补上的地方：

- 真实的 `扣非净利润同比增长率` 仍然缺失
- 当前仍用 `扣非 EPS 同比增速` 代理

### 11.2 实验结果

汇总文件：

- `results/quality_dividend_optimization_round2_plus/experiment_comparison.csv`
- `results/quality_dividend_optimization_round2_plus/experiment_comparison.md`

本轮共比较 4 个版本：

1. `cov100_top20`
2. `cov100_top25`
3. `cov120_top20`
4. `cov120_top25`

结果如下：

1. `cov120_top25`
   - 年化收益：17.38%
   - 夏普：0.930
   - 最大回撤：-26.75%
   - 平均持仓：23.11
   - 平均换手：54.68%

2. `cov120_top20`
   - 年化收益：16.87%
   - 夏普：0.921
   - 最大回撤：-28.68%
   - 平均持仓：19.30
   - 平均换手：55.85%

3. `cov100_top25`
   - 年化收益：16.59%
   - 夏普：0.892
   - 最大回撤：-27.01%
   - 平均持仓：23.33
   - 平均换手：54.62%

4. `cov100_top20`
   - 年化收益：16.09%
   - 夏普：0.848
   - 最大回撤：-28.00%
   - 平均持仓：19.37
   - 平均换手：56.68%

作为参照：

- 第二轮最佳 `r2_core_top25`
  - 年化收益：18.47%
  - 夏普：0.950
  - 最大回撤：-22.98%

### 11.3 结论

结论非常明确：

- 把 `股利稳定性 + 红利覆盖率` 直接作为硬过滤加进去之后，策略明显变得更保守
- 换手继续下降，但收益和 Sharpe 继续下滑
- 这说明方向本身没有错，但当前实现方式“过硬”了

更具体地说：

- `step6` 过后平均还有 `58` 只
- 加了 `股利稳定性` 后降到 `38` 只左右
- 再加 `覆盖率 > 1.2` 后只剩 `31` 只左右
- 然后再做波动率过滤和排序，最终很多期已经逼近持仓上限

当前判断：

- 这两个新因子适合保留
- 但更适合做“排序加分”或“软约束”，不适合继续作为强硬生死线
- 下一轮如果继续优化，最值得做的是：
  - 将 `股利稳定性` 改成评分项
  - 将 `红利覆盖率` 从硬阈值改成评分 + 极端淘汰
  - 再配合持仓缓冲区，而不是继续堆新的硬过滤

## 12. 第四轮优化：外部利率 Overlay + 4/30 分红事件权重增强

### 12.1 新增数据

本轮首次接入了 Tushare 新拉下来的两类可用数据：

- `china_yield_curve`
  - 覆盖 27 个换仓点交易日
  - 提取中国国债 `2Y` 和 `10Y`
- `dividend`
  - 覆盖 `20140630-20251231`
  - 可用于识别持仓期内真实 `ex-date`

对应文件：

- `market_data/tushare_round4.sqlite3`
- `results/round4_incremental_exploration.md`

### 12.2 先验探索结论

正式回测前，先做了增量探索，结论是：

- 中国利率可以作为仓位层信号
- 最有效的不是激进 `100/50`，而是轻仓 `100/75`
- 分红事件不适合全局增强
- 只在 `4/30` 这批股票里，`ex-date <= 30天` 的标的表现更好
- `8/31` 和 `10/31` 不适合强行叠加分红事件因子

### 12.3 实现方式

本轮新增脚本：

- `scripts/quality_dividend_round4_backtest.py`
- `scripts/optimize_quality_dividend_round4.py`

设计原则：

- 不改老的 round1/2/3 主逻辑
- 以当前最强基线 `hard_filter_t1` 为选股核心
- 在此基础上叠加两类增强：
  - 仓位层：`CGB 10Y + 10Y-2Y` 的 `100/75` 轻仓 overlay
  - 权重层：仅对 `4/30` 且 `ex-date <= 30天` 的股票做权重倾斜

### 12.4 实验结果

汇总文件：

- `results/quality_dividend_optimization_round4/experiment_comparison.csv`
- `results/quality_dividend_optimization_round4/experiment_comparison.md`

本轮共比较 6 个版本：

1. `baseline_hard_filter`
2. `overlay_cgb_75`
3. `april_event_tilt_150`
4. `april_event_tilt_200`
5. `overlay_cgb_75_april_tilt_150`
6. `overlay_cgb_75_april_tilt_200`

结果如下：

1. `overlay_cgb_75_april_tilt_200`
   - 年化收益：19.93%
   - 年化波动：17.73%
   - 夏普：1.030
   - 最大回撤：-21.12%
   - 平均仓位：82.41%

2. `overlay_cgb_75_april_tilt_150`
   - 年化收益：19.61%
   - 年化波动：17.63%
   - 夏普：1.020
   - 最大回撤：-21.23%
   - 平均仓位：82.41%

3. `overlay_cgb_75`
   - 年化收益：19.17%
   - 年化波动：17.53%
   - 夏普：1.005
   - 最大回撤：-21.36%
   - 平均仓位：82.41%

4. `april_event_tilt_200`
   - 年化收益：22.63%
   - 年化波动：21.06%
   - 夏普：0.992
   - 最大回撤：-27.23%

5. `april_event_tilt_150`
   - 年化收益：22.27%
   - 年化波动：20.95%
   - 夏普：0.983
   - 最大回撤：-27.36%

6. `baseline_hard_filter`
   - 年化收益：21.78%
   - 年化波动：20.84%
   - 夏普：0.968
   - 最大回撤：-27.52%

### 12.5 结论

这轮的结论很重要：

- 中国利率 overlay 是有效增强，不只是“降回撤”，而是确实把 Sharpe 推上了 `1.00+`
- `4/30` 分红事件权重增强单独使用时，主要提高收益，但对 Sharpe 改善有限
- 两者叠加后效果最好，说明“仓位层 + 事件层”是可叠加的

当前 round4 的最优版本已经变成：

- `overlay_cgb_75_april_tilt_200`
  - 夏普：1.030
  - 最大回撤：-21.12%

相对基线：

- 夏普从 `0.968` 提升到 `1.030`
- 最大回撤从 `-27.52%` 改善到 `-21.12%`
- 年化收益从 `21.78%` 降到 `19.93%`

当前判断：

- 这不是最终答案，但这是第一次通过“外部数据层”拿到真正的 Sharpe 提升
- 下一步已经不该再纠缠单纯财务阈值，而应该继续强化：
  - 更完整的 macro regime
  - 更完整的事件层
  - 行业层约束和风险分散

## 13. 第五轮预探索：补入 M1/M2 与中美 2Y 利差

### 13.1 新增数据

本轮额外接入了两份 Eastmoney 导出的宏观数据：

- 中美国债收益率序列
  - 含中国 `2Y/5Y/10Y/30Y`
  - 含美国 `2Y/5Y/10Y/30Y`
  - 含 `us_minus_cn_2y`
- `M1/M2`
  - 使用月度同比数据
  - 构造 `M2-M1` 剪刀差

对应文件：

- `results/round5_macro_exploration.md`
- `results/round5_macro_exploration.json`

### 13.2 对齐方式

为了避免明显时点偏差，本轮采用：

- 利率：使用换仓执行日前最近可得交易日
- `M1/M2`：每个换仓点只使用上一个自然月数据

### 13.3 预探索结论

先在两个底层版本上做了 period-level 宏观 overlay 探索：

1. `baseline_hard_filter`
2. `round4_best`

结论如下：

- `M2-M1` 剪刀差高的阶段，策略表现明显更好
- `us_minus_cn_2y` 较高、也就是中美短端利差更偏向防御风格的阶段，策略表现也更好
- 说明这两个因子确实有“状态识别能力”

更具体地说，在 `baseline_hard_filter` 上：

- `M2-M1` 高区间
  - 年化：17.71%
  - 夏普：1.096
  - 最大回撤：-9.13%
- `M2-M1` 低区间
  - 年化：6.31%
  - 夏普：0.757
  - 最大回撤：-20.14%

在 `round4_best` 上：

- `M2-M1` 高区间
  - 年化：17.05%
  - 夏普：1.121
  - 最大回撤：-7.27%
- `M2-M1` 低区间
  - 年化：5.40%
  - 夏普：0.781
  - 最大回撤：-15.08%

说明：

- 这两个宏观变量有用
- 但它们更像“风格过滤器”，不是单独就能把 Sharpe 大幅拉升的主开关

### 13.4 Overlay 探索结果

在 `baseline_hard_filter` 上，最好的简单规则是：

- 只要 `M2-M1` 或 `us_minus_cn_2y` 其中一个处于高状态，就保持 `100%`
- 两者都弱时，降到 `75%`

这个 `either_75` 规则的探索结果：

- 年化：18.09%
- 夏普：0.975
- 最大回撤：-15.39%

对比 baseline：

- baseline
  - 年化：18.67%
  - 夏普：0.953
  - 最大回撤：-20.14%

所以它能改善风险收益比，但提升幅度不大。

在 `round4_best` 上继续叠加这两个因子时：

- 最好的简单规则仍然只是把 Sharpe 提到 `0.996` 左右
- 仍然低于当前正式 round4 最优 `1.030`

### 13.5 当前判断

这一轮结论也很明确：

- `M1/M2` 和中美 `2Y` 利差不是噪音
- 但在现阶段，它们更适合作为：
  - 风险过滤器
  - 辅助仓位因子

而不是：

- 单独决定仓位的核心总开关

当前最优路径仍然是：

- 保留 round4 的：
  - 中国利率 overlay
  - `4/30` 分红事件权重增强
- 下一步把：
  - `M2-M1`
  - 中美 `2Y`
  - 行业层约束
  - 现金流层

一起做成更完整的 round5，而不是只加一个新的粗阈值宏观规则。

## 14. Round4 深度微调

这一轮没有改动原 round4 脚本逻辑，只在其上做了更细的参数搜索，并把结果汇总到：

- `results/_round4_tune_manual/tuning_summary.md`
- `results/_round4_tune_manual/tuning_summary.csv`

### 14.1 关键发现

先前正式 round4 最优是：

- `overlay_cgb_75_april_tilt_200`
  - 年化：19.93%
  - 波动：17.73%
  - 夏普：1.030
  - 最大回撤：-21.12%

进一步微调后，`4/30` 事件增强的有效窗口非常清晰：

- `20天窗口` 持续优于 `10天` 和 `15天`
- 事件权重乘数从 `2x` 一路提高到 `10x-12x` 仍在改善 Sharpe
- 说明当前真正有效的 enhancement 不是“凡有分红事件都加分”，而是：
  - 保留利率轻仓过滤
  - 在 `4/30` 对 `20天内除息` 的标的显著提高风险预算

### 14.2 当前最优参数

当前人工微调最优版本是：

- `low10y75_m120_w20`
  - overlay: `low_10y_75`
  - april_event_tilt_multiplier: `12.0`
  - april_event_window_days: `20`
  - 年化：23.56%
  - 波动：19.99%
  - 夏普：1.076
  - 最大回撤：-21.77%

相比正式 round4 最优：

- 年化从 `19.93%` 提升到 `23.56%`
- 夏普从 `1.030` 提升到 `1.076`
- 回撤略变差，但仍显著好于最初严格基线的 `-27.52%`

### 14.3 路径边界

这轮也把这条 enhancement 的天花板摸出来了：

- `low_10y_75 + 20天窗口` 明显优于 `low_10y_and_steep_75`
- 乘数大约在 `10x-12x` 一带最优
- 继续推到 `20x` 后 Sharpe 已经开始回落
- `50x`、`100x` 更明显回落

也就是说，这条路是有效的，但已经接近极限，不太可能仅靠继续调 `4月事件乘数` 就把 Sharpe 再大幅抬升。

### 14.4 风险提示

需要明确一点：这轮优化虽然有效，但还带有明显的事件集中风险。

- `4月` 被加权的标的平均只占全部换仓期的很小一部分
- holding review 显示，事件增强的收益贡献来自少数高收益样本放大
- 因此这轮结果更适合被理解为：
  - 一个确认有效的增强方向
  - 一个可作为 round5 底层模块的事件预算规则

而不是最终可以直接实盘上线的终局参数。

## 15. Round6 布林带下轨等待入场实验

这一轮实验只针对高股息单策略，不涉及组合层。

实验方法：

- 股票池、利率 overlay、`4/30` 事件增强都保持当前最优单策略不变
- 当前最优单策略基线：
  - `overlay_mode = low_10y_75`
  - `april_event_tilt_multiplier = 12.0`
  - `april_event_window_days = 20`
- 只修改入场方式：
  - `immediate`: 换仓执行日直接买
  - `wait_boll_lower`: 不立刻买，等价格触发布林带下轨后再买

布林带等待版默认规则：

- 使用执行日前历史收盘价计算布林带
- 触发条件分为：
  - `low <= 下轨`
  - `close <= 下轨`
- 触发后下一交易日开盘买入
- 如果整个持有期都不触发，则该股票当期不买

结果汇总：

- `results/quality_dividend_optimization_round6/experiment_comparison.md`
- `results/quality_dividend_optimization_round6/experiment_comparison.csv`

### 15.1 基线表现

- `immediate_best`
  - 年化：23.56%
  - 波动：19.99%
  - 夏普：1.076
  - 最大回撤：-21.77%

### 15.2 布林带等待版结果

- `boll_close_20_20`
  - 年化：13.36%
  - 波动：14.31%
  - 夏普：0.948
  - 最大回撤：-17.02%
  - 平均实际等待：25.68 个交易日

- `boll_low_20_15`
  - 年化：13.68%
  - 波动：16.71%
  - 夏普：0.851
  - 最大回撤：-22.72%
  - 平均实际等待：14.35 个交易日

- `boll_low_20_20`
  - 年化：12.30%
  - 波动：15.46%
  - 夏普：0.827
  - 最大回撤：-20.21%
  - 平均实际等待：20.02 个交易日

- `boll_low_15_20`
  - 年化：13.12%
  - 波动：16.81%
  - 夏普：0.818
  - 最大回撤：-21.73%
  - 平均实际等待：16.21 个交易日

### 15.3 结论

这轮结论非常明确：

- “等布林带下轨再买”没有提升这套高股息单策略的 Sharpe
- 所有等待入场版本都显著跑输 `immediate_best`
- 最好的等待版是 `boll_close_20_20`，但 Sharpe 也只有 `0.948`
- 等待入场确实降低了波动，也在部分版本上降低了回撤
- 但收益损失远大于风险改善，导致风险收益比整体变差

### 15.4 原因判断

从执行统计看，问题不在于“完全买不到”，而在于：

- 平均每期仍然能买到约 `10` 只股票
- 但平均实际入场延迟大约 `14-26` 个交易日
- 这意味着策略经常错过换仓后早期那一段上涨

所以对这套高股息策略来说：

- 布林带下轨更像“抄回调”的入场模型
- 但当前高股息 alpha 更偏向“换仓后直接持有”
- 等待回调会系统性丢掉趋势段和估值修复段

### 15.5 后续启发

如果继续沿这个方向优化，更合理的不是“全仓都等下轨”，而是：

- 一部分仓位立即买入
- 一部分仓位等待回调再补

也就是把布林带择时从“全有或全无”改成“分批入场增强层”。

## 16. Round7 追踪止盈实验

在 round6 的统计里，我们已经确认：

- 平均最终收益只有 `4.40%`
- 但平均区间最大涨幅达到 `18.78%`
- 平均从最高点回吐 `14.38%`

所以 round7 的目标不是“固定止盈”，而是测试：

- 先浮盈达到一定阈值
- 再从高点回撤一定比例就卖出

也就是：

- `activate_return`
- `trailing_drawdown`

的组合优化。

### 16.1 第一轮网格结果

结果汇总：

- `results/quality_dividend_optimization_round7/experiment_comparison.md`
- `results/quality_dividend_optimization_round7/experiment_comparison.csv`

在第一轮网格里，最好的是：

- `tp_trail_15_12`
  - 激活阈值：`15%`
  - 追踪回撤：`12%`
  - 年化：20.77%
  - 波动：16.50%
  - 夏普：1.126
  - 最大回撤：-14.41%

对比无止盈基线：

- `baseline_no_tp`
  - 年化：23.56%
  - 波动：19.99%
  - 夏普：1.076
  - 最大回撤：-21.77%

说明：

- 动态止盈是有效的
- 它明显压低了波动和回撤
- 并且夏普已经超过基线

### 16.2 第二轮局部细搜

我继续在最优附近做了局部搜索，结果汇总：

- `results/_round7_tune_manual/tuning_summary.md`
- `results/_round7_tune_manual/tuning_summary.csv`

当前最优参数更新为：

- `tp_trail_15_14`
  - 激活阈值：`15%`
  - 追踪回撤：`14%`
  - 年化：23.94%
  - 波动：17.27%
  - 夏普：1.233
  - 最大回撤：-15.56%

几个重要备选：

- `tp_trail_12_14`
  - 年化：22.92%
  - 波动：16.54%
  - 夏普：1.231
  - 最大回撤：-13.43%

- `tp_trail_18_14`
  - 年化：24.17%
  - 波动：17.66%
  - 夏普：1.221
  - 最大回撤：-17.04%

### 16.3 当前结论

这轮结论很强：

- “卖在更高价”这条路是成立的
- 而且效果明显好于“买在更便宜”的布林带等待入场

相对当前最佳无止盈版本：

- 年化从 `23.56%` 提升到 `23.94%`
- 夏普从 `1.076` 提升到 `1.233`
- 最大回撤从 `-21.77%` 改善到 `-15.56%`

这说明这套高股息策略的更优增强层，不是：

- 延迟买入

而是：

- 持有后在盈利阶段做追踪止盈

### 16.4 参数风格判断

从这一轮的参数面看：

- 过紧的止盈会明显伤收益
- 过高的激活阈值又容易错过保护
- 当前最优区域集中在：
  - 激活阈值 `12%-18%`
  - 追踪回撤 `14%-15%`

也就是说，这套策略更适合：

- 中等偏宽的追踪止盈

而不是：

- 很早就卖
- 或者特别紧的止盈带

## 17. Round8 分批止盈实验

新增脚本：

- `scripts/quality_dividend_round8_scaleout_backtest.py`
- `scripts/optimize_quality_dividend_round8_scaleout.py`

结果目录：

- `results/quality_dividend_optimization_round8/`

测试内容：

- 在当前最优 `tp_trail_15_14` 基础上，继续测试：
  - 先卖一部分，剩余持有到期
  - 先卖一部分，剩余继续二次追踪止盈

核心结果：

- `full_15_14`
  - 年化：23.94%
  - 波动：17.27%
  - 夏普：1.233
  - 最大回撤：-15.56%

- `partial_hold_15_14_f67`
  - 年化：23.86%
  - 波动：17.85%
  - 夏普：1.196
  - 最大回撤：-17.67%

- `partial_retrail_15_14_f50`
  - 年化：23.35%
  - 波动：17.71%
  - 夏普：1.180
  - 最大回撤：-16.90%

结论：

- 分批止盈没有打赢“全仓追踪止盈”
- 它能保留一部分收益，但波动下降不够、回撤改善也不如直接全卖
- 当前最优仍然是：`tp_trail_15_14`

## 18. Round9 选择性止盈实验

新增脚本：

- `scripts/quality_dividend_round9_selective_tp_backtest.py`
- `scripts/optimize_quality_dividend_round9_selective_tp.py`

结果目录：

- `results/quality_dividend_optimization_round9/`

实验动机：

- 对 `tp_trail_15_14` 的逐笔持仓做归因后发现：
  - 非 4 月事件票平均受益于止盈
  - 4 月事件票平均反而被止盈拖累

关键实证：

- 非事件票：
  - baseline 平均收益：`4.11%`
  - 止盈后平均收益：`4.36%`
  - 平均提升：`+0.25%`

- 4 月事件票：
  - baseline 平均收益：`8.46%`
  - 止盈后平均收益：`7.48%`
  - 平均提升：`-0.98%`

正式回测结果：

- `tp_all_15_14`
  - 年化：23.94%
  - 波动：17.27%
  - 夏普：1.233
  - 最大回撤：-15.56%

- `tp_non_event_15_14`
  - 年化：24.46%
  - 波动：17.77%
  - 夏普：1.228
  - 最大回撤：-15.56%

- `tp_non_event_12_14`
  - 年化：23.59%
  - 波动：17.41%
  - 夏普：1.209
  - 最大回撤：-15.21%

- `tp_event_15_14`
  - 年化：23.03%
  - 波动：19.50%
  - 夏普：1.076
  - 最大回撤：-21.77%

结论：

- “只对事件票止盈”基本无效
- “只对非事件票止盈”能把年化继续抬高，但 Sharpe 仍略低于全体 `15/14`
- 这说明当前最优并不是“缩小止盈范围”，而是继续保留全体追踪止盈
- 但一个新认知已经成立：4 月事件票更适合顺势持有，不适合过早止盈

## 19. Round10 事件/非事件差异化止盈

新增脚本：

- `scripts/optimize_quality_dividend_round10_hybrid_tp.py`

实现方式：

- 继续复用 `scripts/quality_dividend_round9_selective_tp_backtest.py`
- 对非事件票保留原来的 `15%` 激活、`14%` 追踪回撤
- 对 4 月事件票使用更宽松的止盈阈值，只在更大涨幅后才启动保护

实验动机：

- Round9 已经证明：
  - 4 月事件票平均被“过早止盈”伤到
  - 但完全不给它止盈，Sharpe 又不如全体止盈
- 所以最合理的下一步是：
  - 不是关闭事件票止盈
  - 而是给事件票更大的顺势空间

正式回测结果：

- `hybrid_non15_14_event25_12`
  - 非事件：`15/14`
  - 事件：`25/12`
  - 年化：24.34%
  - 波动：17.27%
  - 夏普：1.252
  - 最大回撤：-15.56%

- `hybrid_non15_14_event25_14`
  - 年化：24.19%
  - 波动：17.30%
  - 夏普：1.244
  - 最大回撤：-15.56%

- 原最优 `tp_all_15_14`
  - 年化：23.94%
  - 波动：17.27%
  - 夏普：1.233
  - 最大回撤：-15.56%

结论：

- 新的最优版本已经更新为：`hybrid_non15_14_event25_12`
- 提升不是来自更强的风险压缩，而是来自：
  - 在不增加回撤的前提下
  - 让事件票多保留一段趋势利润
- 这条路说明：
  - 这套高股息策略的最佳出场层，不是统一规则
  - 而是按“事件型持仓”和“普通持仓”做差异化止盈
