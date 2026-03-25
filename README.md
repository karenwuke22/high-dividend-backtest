# high-dividend-backtest

A-share high dividend backtesting and optimization workspace.

## Included

- strategy and experiment scripts in `scripts/`
- experiment outputs and summaries in `results/`
- source Excel workbooks in `高质量股息数据/` and `高质量股息数据_补列修复/`
- project notes and mappings

## Excluded

Large local market databases under `market_data/` are ignored from git because they exceed normal GitHub repository limits. Rebuild them locally with the provided fetch scripts.

## Current highlights

- base high-dividend hard-filter backtest
- round1-round4 optimization experiments
- macro overlay exploration with rates and M1/M2
- round4 manual tuning summary under `results/_round4_tune_manual/`
