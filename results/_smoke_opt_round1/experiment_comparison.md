# Round 1 Quality Dividend Optimization

## Settings
- Start date: 20240430
- End date: 20251031
- Execution lag days: 1
- Buy cost / sell cost (bps): 0.0 / 0.0
- Entry slippage / exit slippage (bps): 0.0 / 0.0

## Best Variants
- Highest annualized return: `hard_filter_t1` -> 37.49%
- Highest Sharpe: `hard_filter_t1` -> 1.536
- Smallest drawdown: `hard_filter_t1` -> -11.61%

## Experiments
- `hard_filter_t1`: ann_return=37.49%, vol=22.20%, sharpe=1.536, max_dd=-11.61%, avg_selected=10.50, turnover=86.96%, output=`results/_smoke_opt_round1/hard_filter_t1`
- `score_top25_t1`: ann_return=22.54%, vol=20.36%, sharpe=1.071, max_dd=-18.86%, avg_selected=25.00, turnover=88.80%, output=`results/_smoke_opt_round1/score_top25_t1`
- `score_top30_t1`: ann_return=22.20%, vol=20.36%, sharpe=1.067, max_dd=-18.41%, avg_selected=30.00, turnover=88.67%, output=`results/_smoke_opt_round1/score_top30_t1`
- `score_top20_t1`: ann_return=22.22%, vol=21.01%, sharpe=1.040, max_dd=-18.90%, avg_selected=20.00, turnover=90.00%, output=`results/_smoke_opt_round1/score_top20_t1`
- `score_top15_t1`: ann_return=20.08%, vol=20.71%, sharpe=0.938, max_dd=-16.04%, avg_selected=15.00, turnover=93.33%, output=`results/_smoke_opt_round1/score_top15_t1`
