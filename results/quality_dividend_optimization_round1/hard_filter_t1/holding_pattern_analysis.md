# Holding Pattern Analysis

## Scope

- Strategy: `results/quality_dividend_optimization_round1/hard_filter_t1`
- Sample:
  - 27 rebalance periods
  - 304 holding-period observations
  - Average holding return: `4.40%`
  - Median holding return: `0.56%`
  - Holding win rate: `51.32%`

## Core Findings

### 1. `payout_ratio` is the strongest stable positive signal

Across the 304 historical holdings:

- `payout_ratio` top 30% holdings average return: `7.57%`
- `payout_ratio` bottom 30% holdings average return: `2.20%`
- Spread: `+5.38%`

Cross-sectional period-by-period analysis also supports it:

- Average correlation between `payout_ratio` and next holding return: `+0.152`
- Positive correlation periods占比: `61.54%`

Interpretation:

- 你当前策略里，真正稳定有效的不是“高 ROE + 高增速”，而是“高且可兑现的分红能力”
- 这个因子应该保留为核心，甚至可以在第二轮里进一步提高权重

### 2. 当前 `ROE` 的筛选方向可能偏了

历史持仓显示：

- `roe_latest` bottom 30% average return: `6.48%`
- `roe_latest` top 30% average return: `2.33%`
- Spread: `-4.15%`

- `roe_change` bottom 30% average return: `5.18%`
- `roe_change` top 30% average return: `0.76%`
- Spread: `-4.42%`

Cross-sectional period分析也一致：

- `roe_latest` average period correlation: `-0.040`
- `roe_change` average period correlation: `-0.039`

Interpretation:

- 你现在的规则偏向“高 ROE、ROE 改善明显”的股票
- 但在这套高股息宇宙里，这类股票往往更像“景气股/周期股/白马弹性股”，而不是最稳的红利资产
- 也就是说，`ROE` 适合做“下限约束”，不适合继续做“越高越好”的强筛选

### 3. 高增长并没有带来更好的持仓收益，反而在弱市里更伤

全样本看：

- `revenue_growth` bottom 30% average return: `4.83%`
- `revenue_growth` top 30% average return: `4.04%`

- `eps_growth_latest` bottom 30% average return: `3.70%`
- `eps_growth_latest` top 30% average return: `2.77%`

更重要的是在组合下跌期：

- `revenue_growth` top 30% 相比 bottom 30% 差 `-6.39%`
- `eps_growth_latest` top 30% 相比 bottom 30% 差 `-6.09%`
- `roe_change` top 30% 相比 bottom 30% 差 `-4.12%`

Interpretation:

- 当前策略在“高股息”框架里掺入了过多成长暴露
- 强增长在上涨环境里未必明显增厚收益，但在下跌环境里会显著拖累防御性
- 这是这套策略最值得修的地方

### 4. `roe_volatility` 和 `price_volatility` 不是越低越好，极低值不一定最优

历史持仓里：

- `roe_volatility` 最低 20% 组收益并不差，但不是最优
- `price_volatility` 最优组也不是最低 20%，而是中低到中等区间更好

Interpretation:

- 你的“低波”条件方向没错，但阈值可能偏硬
- 极端追求低波，容易把收益弹性一起过滤掉
- 第二轮更适合改成“低波加分”或“只剔除最高波动组”，而不是很硬地卡到后 30%

### 5. `PE` 在当前规则下几乎没有提供有效分层

从持仓历史看：

- `pe_ttm` top 30% vs bottom 30% 收益差只有 `-0.36%`
- 平均 period correlation 也接近 0

Interpretation:

- `PE < 50` 太宽了，只是一个防极端约束，不是有效 alpha
- 如果要让估值维度真正起作用，需要更细，比如：
  - `PE < 20/25`
  - 或者直接用分位数而不是绝对阈值

### 6. 8 月换仓的个股胜率最弱，但“直接跳过 8 月”并不能解决问题

按换仓月份拆分的个股层面表现：

- `04` 月换仓：平均持股收益 `2.71%`
- `08` 月换仓：平均持股收益 `-0.12%`
- `10` 月换仓：平均持股收益 `10.99%`

我额外做了一个测试：

- 直接跳过所有 `08` 月换仓，只保留 `04/10`
- 结果：
  - Annualized return: `15.88%`
  - Annualized volatility: `19.15%`
  - Sharpe: `0.833`
  - Max drawdown: `-27.03%`

Interpretation:

- 8 月信号确实弱
- 但问题不只是“8 月要不要换”
- 更像是：8 月这批股票里混入了太多高成长/高景气暴露，应该改 8 月筛选口径，而不是粗暴取消

## Repeated Winners And Losers

重复出现且表现偏强的标的：

- `603298.SH` 杭叉集团
- `002304.SZ` 洋河股份
- `600897.SH` 厦门空港
- `600285.SH` 羚锐制药
- `000333.SZ` 美的集团
- `601288.SH` 农业银行

重复出现且表现偏弱的标的：

- `601928.SH` 凤凰传媒
- `600887.SH` 伊利股份
- `600741.SH` 华域汽车
- `600761.SH` 安徽合力
- `601900.SH` 南方传媒
- `601398.SH` 工商银行

Interpretation:

- 重复强势股多为“高分红 + 现金流稳定 + 不依赖高增速兑现”的资产
- 重复弱势股里有一部分属于“传统高分红，但缺乏再定价弹性”的纯防御资产
- 所以第二轮不应该简单追求“更纯防御”，而应该做“核心防御 + 适度弹性”的平衡

## A Tested Defensive Variant

我基于历史持仓规律，做了一版小范围验证：

- 保留：
  - `payout_ratio > 30`
  - 三期股息率前 30%
  - `roe_change > -5%`
  - `revenue_growth > 0`
  - `eps_growth_latest`、`np_growth_change`、`eps_growth_change` 基本合法性约束
  - `PE < 50`
- 但评分逻辑改为偏防御：
  - 更高 `payout_ratio`
  - 更高三期平均股息率
  - 更低 `roe_latest`
  - 更低 `roe_change`
  - 更低 `roe_volatility`
  - 更低 `price_volatility`
  - 更低 `revenue_growth`
  - 更低 `eps_growth_latest`
  - 更低 `PE`

结果：

- Annualized return: `18.04%`
- Annualized volatility: `19.30%`
- Sharpe: `0.874`
- Max drawdown: `-22.62%`
- Total return: `306.50%`

Interpretation:

- 这个方向显著改善了回撤
- 但还没有打赢当前 `hard_filter_t1` 的收益和 Sharpe
- 说明“更防御”是有价值的，但不能一步走太狠

## Optimization Recommendations

### Round 2 recommended direction

建议不要继续沿着“更高 ROE、更高成长、更高景气”走，而要改成下面这个结构：

1. 保留硬门槛

- `payout_ratio > 30`
- 三期股息率位于前 30%
- `roe_change > -5%`
- `revenue_growth > 0`
- `eps_growth_latest >= 0`
- `np_growth_change > -10%`
- `eps_growth_change > -10%`

2. 把 `ROE` 从“越高越好”改成“中高即可”

- 不再使用 `ROE top 40%`
- 改成：
  - `roe_latest` 处于中高区间即可
  - 或者对过高 `roe_latest` 给负分

3. 给增长加上“上限”

建议测试：

- `0 < revenue_growth <= 25` 或 `30`
- `0 < eps_growth_latest <= 80` 或按分位数截尾
- `roe_change` 不仅要 `>-5%`，还应限制过热，比如 `<= 15%`

4. 保留高分红，把它从门槛升级成核心排序因子

- `payout_ratio`
- 三期平均股息率

这两个应成为第二轮评分的主权重

5. 低波条件改成“惩罚极高波动”，不要过度硬筛

- `price_volatility`
- `roe_volatility`

更适合做分数项，或者仅剔除最高一档

6. 增加换手缓冲区

你当前策略还有一个明显问题：

- 持仓数少
- 换手高

建议第二轮加入：

- Top N + buffer
- 原持仓若仍在 `Top N + X` 内就继续持有

这通常比继续微调财务阈值更有效

## Practical Conclusion

如果只用一句话总结：

当前这套高股息策略的主要问题，不是“股息不够高”，而是“在高股息框架里混入了太多高 ROE / 高增长 / 高景气暴露”。

第二轮最值得做的优化不是继续拔高质量，而是：

- 强化高分红本身
- 压掉过热增长
- 让 `ROE` 回到“稳定、不过热”的角色
- 加缓冲区降换手
