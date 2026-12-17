# Rule variants on the reliable backtest

data to 2026-12-16, pool with data 994, sectors known 974

## original_window: 2022-06-24 .. 2026-12-16

| variant | net CAGR (after selling+tax) | net if sold (ILS) | curve CAGR | max DD | 2025 | 6m median | 6m worst | 6m losing | trades | beats QQQ net | DD<=25% |
|---|---|---|---|---|---|---|---|---|---|---|---|
| reliable | +16.5% | 197,570 | +16.6% | -32.2% | -13.4% | +12.3% | -26.8% | 27% | 929 | yes | no |
| skip1m | +15.6% | 191,118 | +15.7% | -36.1% | -11.0% | +11.2% | -29.8% | 29% | 1107 | yes | no |
| sectorcap | +13.5% | 175,853 | +13.5% | -29.8% | -8.7% | +12.3% | -22.0% | 27% | 1000 | no | no |
| invvol | +11.6% | 162,974 | +11.7% | -27.6% | -9.2% | +9.8% | -23.6% | 28% | 907 | no | no |
| all3 | -3.4% | 85,793 | -3.4% | -34.1% | -22.9% | +1.6% | -32.5% | 44% | 1186 | no | no |
| all3+brake | +3.8% | 118,183 | +3.8% | -27.7% | -11.4% | +2.6% | -23.9% | 40% | 1074 | no | no |
| SPY | +11.7% | 163,869 | +14.8% | -16.2% | +2.3% | +9.2% | -13.6% | 19% | - | - | - |
| QQQ | +15.3% | 188,688 | +19.1% | -19.3% | +5.0% | +10.8% | -15.2% | 18% | - | - | - |

sectorcap: sector cap skipped 831 buys; 0 of 512 buys had no known sector
all3: sector cap skipped 804 buys; 0 of 605 buys had no known sector
all3+brake: sector cap skipped 656 buys; 0 of 547 buys had no known sector

## long_window: 2015-01-02 .. 2026-12-16

| variant | net CAGR (after selling+tax) | net if sold (ILS) | curve CAGR | max DD | 2025 | 6m median | 6m worst | 6m losing | trades | beats QQQ net | DD<=25% |
|---|---|---|---|---|---|---|---|---|---|---|---|
| reliable | +14.7% | 513,814 | +14.8% | -35.0% | +0.5% | +6.0% | -23.9% | 34% | 2290 | yes | no |
| skip1m | +13.1% | 433,499 | +13.1% | -35.7% | -1.1% | +5.3% | -25.3% | 36% | 2686 | no | no |
| sectorcap | +10.6% | 332,888 | +10.7% | -44.0% | -3.9% | +4.4% | -23.9% | 40% | 2436 | no | no |
| invvol | +9.8% | 306,546 | +9.9% | -33.6% | -0.0% | +4.7% | -26.5% | 36% | 2264 | no | no |
| all3 | +7.1% | 225,388 | +7.1% | -36.1% | -16.5% | +2.6% | -30.2% | 38% | 2776 | no | no |
| all3+brake | +9.3% | 289,720 | +9.3% | -29.1% | -11.4% | +3.4% | -23.9% | 37% | 2764 | no | no |
| SPY | +9.4% | 293,559 | +11.3% | -30.1% | +2.3% | +6.1% | -22.4% | 24% | - | - | - |
| QQQ | +13.8% | 466,683 | +16.0% | -27.5% | +5.0% | +9.0% | -24.3% | 22% | - | - | - |

sectorcap: sector cap skipped 1273 buys; 0 of 1245 buys had no known sector
all3: sector cap skipped 1268 buys; 0 of 1491 buys had no known sector
all3+brake: sector cap skipped 1010 buys; 0 of 1405 buys had no known sector
