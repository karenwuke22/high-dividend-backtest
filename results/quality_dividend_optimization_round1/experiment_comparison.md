# Round 1 Quality Dividend Optimization

## Settings
- Start date: 20170430
- End date: 20251031
- Execution lag days: 1
- Buy cost / sell cost (bps): 0.0 / 0.0
- Entry slippage / exit slippage (bps): 0.0 / 0.0

## Best Variants
- Highest annualized return: `hard_filter_t1` -> 21.78%
- Highest Sharpe: `hard_filter_t1` -> 0.968
- Smallest drawdown: `score_top30_t1` -> -24.04%

## Experiments
- `hard_filter_t1`: ann_return=21.78%, vol=20.84%, sharpe=0.968, max_dd=-27.52%, avg_selected=11.26, turnover=74.78%, output=`results/quality_dividend_optimization_round1/hard_filter_t1`
- `score_top30_t1`: ann_return=19.13%, vol=19.63%, sharpe=0.954, max_dd=-24.04%, avg_selected=29.96, turnover=77.92%, output=`results/quality_dividend_optimization_round1/score_top30_t1`
- `score_top25_t1`: ann_return=17.75%, vol=19.77%, sharpe=0.901, max_dd=-24.60%, avg_selected=25.00, turnover=76.92%, output=`results/quality_dividend_optimization_round1/score_top25_t1`
- `score_top20_t1`: ann_return=17.27%, vol=20.01%, sharpe=0.889, max_dd=-25.44%, avg_selected=20.00, turnover=78.46%, output=`results/quality_dividend_optimization_round1/score_top20_t1`
- `score_top15_t1`: ann_return=16.17%, vol=19.70%, sharpe=0.831, max_dd=-25.22%, avg_selected=15.00, turnover=78.72%, output=`results/quality_dividend_optimization_round1/score_top15_t1`
