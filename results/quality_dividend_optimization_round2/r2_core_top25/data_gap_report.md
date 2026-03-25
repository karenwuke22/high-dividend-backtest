# Round 2 Data Gap Report

## Implemented With Current Data
- `去年分红比例 > 30%`
- `三期股息率都在前 30%`
- `营收增速 > 0` 且上限截尾
- `扣非 EPS 同比增速` 作为当前可用的 `扣非净利润增速` 代理
- `ROE(TTM)` 区间约束
- `ROE 环比变化率` 区间约束
- `price_volatility` / `roe_volatility` 只剔除最高波动一档
- 分红、波动率、估值排序打分

## Missing From Current Data
- `dividend_stability_3y`: current workbooks do not include 3-year per-share dividend history
- `dividend_coverage_cashflow`: current workbooks and sqlite price databases do not include operating cash flow, cash dividend, or FCF fields
