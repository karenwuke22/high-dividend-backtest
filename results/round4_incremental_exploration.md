# Round4 增量数据探索

## 1. 这批新数据现在能做什么

- `china_yield_curve` 可以直接做换仓层的 `CGB 2Y/10Y` regime。
- `dividend` 可以直接做分红事件增强，而不是只靠静态股息率。
- 现在还做不了现金流、申万行业和 M1/M2，所以本轮实验只做“仓位层 + 事件层”。

## 2. 利率 Regime 观察

- 有效换仓期数：`27`
- `10Y` 中位数：`2.8450`
- `10Y-2Y` 利差中位数：`0.4240`

### 按 10Y 水平分组
- `high`: count=`13`, avg_period_return=`0.046055791356541045`, sharpe=`0.7284420799618728`, max_dd=`-0.2014254459041258`
- `low_or_equal_median`: count=`14`, avg_period_return=`0.08122425466921283`, sharpe=`1.135075737612604`, max_dd=`-0.12212240895311155`

### 按 10Y-2Y 利差分组
- `flat`: count=`13`, avg_period_return=`0.04976637909577686`, sharpe=`0.8076187201285847`, max_dd=`-0.13341932926531475`
- `steep_or_equal_median`: count=`14`, avg_period_return=`0.07777870891135101`, sharpe=`1.0501947792522213`, max_dd=`-0.14099091090384086`

### 按 10Y 变化分组
- `missing`: count=`1`, avg_period_return=`0.04775629694106098`, sharpe=`None`, max_dd=`0.0`
- `rising`: count=`10`, avg_period_return=`0.0862307112165467`, sharpe=`1.1626687325710192`, max_dd=`-0.11893890317733091`
- `falling_or_flat`: count=`16`, avg_period_return=`0.05161259024359284`, sharpe=`0.7808386389711505`, max_dd=`-0.21608502067031465`

## 3. 简单仓位 Overlay 试算

- `baseline_full`: ann_return=`0.186658303720052`, ann_vol=`0.21001979165164458`, sharpe=`0.9531798143571426`, max_dd=`-0.2014254459041258`, avg_exposure=`1.0`
- `low_10y_75`: ann_return=`0.17111875102737129`, ann_vol=`0.19351489236721103`, sharpe=`0.9452750471397862`, max_dd=`-0.1538728501805957`, avg_exposure=`0.8796296296296297`
- `low_10y_and_steep_75`: ann_return=`0.16516300084552027`, ann_vol=`0.18120705545230242`, sharpe=`0.9675747612187361`, max_dd=`-0.1538728501805957`, avg_exposure=`0.8240740740740741`
- `low_10y_half`: ann_return=`0.15467672512289177`, ann_vol=`0.18199468631220267`, sharpe=`0.9102626859517495`, max_dd=`-0.10447444617887536`, avg_exposure=`0.7592592592592593`
- `falling_10y_half`: ann_return=`0.13911827617720784`, ann_vol=`0.17726684408116244`, sharpe=`0.8488013466916153`, max_dd=`-0.17120817840398328`, avg_exposure=`0.8148148148148148`
- `steep_spread_half`: ann_return=`0.1519847899726361`, ann_vol=`0.18109540510458316`, sharpe=`0.8994236853772766`, max_dd=`-0.17120817840398328`, avg_exposure=`0.7592592592592593`
- `low_10y_and_steep_half`: ann_return=`0.1422639107233834`, ann_vol=`0.15893914594457903`, sharpe=`0.9467530475811996`, max_dd=`-0.10447444617887536`, avg_exposure=`0.6481481481481481`
- `low_10y_and_steep_zero`: ann_return=`0.09218885511804054`, ann_vol=`0.14562580737013367`, sharpe=`0.691948888784613`, max_dd=`-0.07030086167457394`, avg_exposure=`0.2962962962962963`

## 4. 分红事件观察

- `event`: count=`128`, avg_holding_return=`0.03258480246149538`, median_holding_return=`-0.0033934673119626613`, win_rate=`0.4921875`
- `non_event`: count=`176`, avg_holding_return=`0.05222615976929474`, median_holding_return=`0.00952937993379166`, win_rate=`0.5284090909090909`
- `event_ex_within_30d`: count=`35`, avg_holding_return=`0.07666959207985449`, median_holding_return=`0.011334754244622935`, win_rate=`0.5428571428571428`
- `event_ex_within_31_90d`: count=`90`, avg_holding_return=`0.013684674880767266`, median_holding_return=`-0.011326713650565368`, win_rate=`0.4666666666666667`
- `event_ex_over_90d`: count=`3`, avg_holding_return=`0.08526608433581573`, median_holding_return=`0.05119027434608503`, win_rate=`0.6666666666666666`
- `august_holdings`: count=`91`, avg_holding_return=`-0.0011763567099943837`, median_holding_return=`-0.020645161290322456`, win_rate=`0.42857142857142855`
- `non_august_holdings`: count=`213`, avg_holding_return=`0.0632380624182008`, median_holding_return=`0.013624622907506545`, win_rate=`0.5492957746478874`

### 按换仓月份拆开
- `april`
  `all`: count=`120`, avg_holding_return=`0.027104962009881398`, win_rate=`0.4666666666666667`
  `event`: count=`115`, avg_holding_return=`0.029732420271955096`, win_rate=`0.46956521739130436`
  `non_event`: count=`5`, avg_holding_return=`-0.03332657801781371`, win_rate=`0.4`
  `event_ex_within_30d`: count=`30`, avg_holding_return=`0.0857358387645149`, win_rate=`0.5666666666666667`
  `event_ex_within_31_90d`: count=`84`, avg_holding_return=`0.010449852177087268`, win_rate=`0.44047619047619047`
- `august`
  `all`: count=`91`, avg_holding_return=`-0.0011763567099943837`, win_rate=`0.42857142857142855`
  `event`: count=`4`, avg_holding_return=`0.012471751813499188`, win_rate=`0.5`
  `non_event`: count=`87`, avg_holding_return=`-0.0018038559524538608`, win_rate=`0.42528735632183906`
  `event_ex_within_30d`: count=`1`, avg_holding_return=`-0.13089204189298598`, win_rate=`0.0`
  `event_ex_within_31_90d`: count=`3`, avg_holding_return=`0.06025968304899424`, win_rate=`0.6666666666666666`
- `october`
  `all`: count=`93`, avg_holding_return=`0.10986141778377427`, win_rate=`0.6559139784946236`
  `event`: count=`9`, avg_holding_return=`0.07797104183806397`, win_rate=`0.7777777777777778`
  `non_event`: count=`84`, avg_holding_return=`0.1132782437779575`, win_rate=`0.6428571428571429`
  `event_ex_within_30d`: count=`4`, avg_holding_return=`0.06056315043811164`, win_rate=`0.5`
  `event_ex_within_31_90d`: count=`3`, avg_holding_return=`0.05768470241558029`, win_rate=`1.0`

## 5. 当前最值得继续做的实验

- 实验 A：优先正式回测 `CGB 10Y + 10Y-2Y` 的 `100/75` 轻仓 overlay。
- 实验 B：只在 `4/30` 做“分红事件加分”，而且优先 `ex-date <= 30 天` 的股票。
- 实验 C：`8/31` 和 `10/31` 不做分红事件增强，避免把弱信号硬塞进模型。
- 实验 D：如果下轮补到 `M1/M2` 和 `us_tycr`，优先把仓位层升级成双因子 regime。
