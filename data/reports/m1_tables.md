# M1 backtest tables (generated)

## Backtest A_open

### Pooled out-of-sample (2015-2023)

| model          |   n |   mae |   rmse |   r2_oos_vs_mean |   spearman |   direction_acc |   top_quintile_mean_gain |   bottom_quintile_mean_gain |
|:---------------|----:|------:|-------:|-----------------:|-----------:|----------------:|-------------------------:|----------------------------:|
| base_mean      | 294 | 0.233 |  0.370 |            0.000 |      0.068 |           0.673 |                    0.172 |                       0.111 |
| ridge          | 294 | 0.237 |  0.365 |            0.029 |      0.078 |           0.660 |                    0.238 |                       0.150 |
| random_forest  | 294 | 0.239 |  0.365 |            0.027 |      0.053 |           0.673 |                    0.188 |                       0.201 |
| ens_top3_inner | 294 | 0.242 |  0.367 |            0.021 |      0.058 |           0.670 |                    0.197 |                       0.165 |
| ens_mean_all   | 294 | 0.243 |  0.368 |            0.014 |      0.053 |           0.670 |                    0.204 |                       0.173 |
| catboost       | 294 | 0.244 |  0.369 |            0.006 |      0.082 |           0.660 |                    0.252 |                       0.165 |
| extra_trees    | 294 | 0.245 |  0.366 |            0.024 |      0.031 |           0.670 |                    0.204 |                       0.139 |
| base_zero      | 294 | 0.245 |  0.410 |           -0.223 |    nan     |           0.327 |                    0.262 |                       0.111 |
| lightgbm       | 294 | 0.249 |  0.375 |           -0.028 |      0.068 |           0.639 |                    0.215 |                       0.158 |
| xgboost        | 294 | 0.252 |  0.375 |           -0.023 |      0.044 |           0.650 |                    0.186 |                       0.192 |
| hist_gb        | 294 | 0.254 |  0.385 |           -0.082 |      0.020 |           0.643 |                    0.179 |                       0.235 |
| base_momentum  | 294 | 0.280 |  0.385 |           -0.081 |      0.032 |           0.656 |                    0.269 |                       0.166 |

### Probabilities

| event      | method             |   n |   base_rate |   brier |   brier_skill_vs_climatology |   ece |
|:-----------|:-------------------|----:|------------:|--------:|-----------------------------:|------:|
| gain_gt_0  | champion_conformal | 294 |       0.673 |   0.244 |                       -0.097 | 0.122 |
| gain_gt_0  | climatology        | 294 |       0.673 |   0.223 |                        0.000 | 0.048 |
| gain_gt_0  | logit_direct       | 294 |       0.673 |   0.242 |                       -0.086 | 0.129 |
| gain_gt_10 | champion_conformal | 294 |       0.459 |   0.279 |                       -0.073 | 0.118 |
| gain_gt_10 | climatology        | 294 |       0.459 |   0.260 |                        0.000 | 0.110 |
| gain_gt_20 | champion_conformal | 294 |       0.347 |   0.246 |                        0.015 | 0.119 |
| gain_gt_20 | climatology        | 294 |       0.347 |   0.250 |                        0.000 | 0.153 |
| gain_gt_30 | champion_conformal | 294 |       0.272 |   0.207 |                        0.047 | 0.077 |
| gain_gt_30 | climatology        | 294 |       0.272 |   0.217 |                        0.000 | 0.142 |

### 80% interval coverage

| method             |   nominal |   empirical_coverage |   median_width_simple_return |   n |
|:-------------------|----------:|---------------------:|-----------------------------:|----:|
| champion_conformal |     0.800 |                0.728 |                        0.737 | 294 |
| climatology        |     0.800 |                0.643 |                        0.478 | 294 |

### By year (MAE / Spearman)

            mae                                                                spearman                                            
model base_mean base_momentum catboost ens_mean_all ens_top3_inner  ridge base_momentum catboost ens_mean_all ens_top3_inner  ridge
year                                                                                                                               
2015      0.126         0.121    0.129        0.122          0.121  0.121         0.027    0.010        0.013          0.061  0.329
2016      0.133         0.163    0.142        0.145          0.139  0.148        -0.260   -0.000       -0.078         -0.043 -0.086
2017      0.241         0.290    0.249        0.255          0.259  0.258        -0.108   -0.071       -0.155         -0.315 -0.380
2018      0.171         0.255    0.235        0.237          0.239  0.193        -0.270    0.044        0.006          0.011  0.091
2019      0.198         0.197    0.192        0.199          0.197  0.200         0.014    0.221        0.025          0.171 -0.129
2020      0.461         0.515    0.447        0.444          0.440  0.449        -0.071    0.266        0.160          0.345 -0.099
2021      0.335         0.409    0.327        0.328          0.329  0.333        -0.240    0.277        0.177          0.185  0.067
2022      0.135         0.176    0.164        0.152          0.156  0.134        -0.006   -0.030       -0.084         -0.058  0.029
2023      0.247         0.287    0.258        0.254          0.250  0.245        -0.060   -0.047        0.014          0.027  0.060

### By regime

| regime           | model          |   n |   mae |   spearman |   mean_actual_gain |
|:-----------------|:---------------|----:|------:|-----------:|-------------------:|
| cool_primary_mkt | base_mean      | 102 | 0.194 |      0.051 |              0.174 |
| cool_primary_mkt | base_momentum  | 102 | 0.200 |     -0.007 |              0.174 |
| cool_primary_mkt | catboost       | 102 | 0.210 |      0.002 |              0.174 |
| cool_primary_mkt | ens_mean_all   | 102 | 0.206 |      0.047 |              0.174 |
| cool_primary_mkt | ens_top3_inner | 102 | 0.207 |      0.064 |              0.174 |
| cool_primary_mkt | ridge          | 102 | 0.196 |      0.065 |              0.174 |
| hot_primary_mkt  | base_mean      | 192 | 0.254 |      0.096 |              0.224 |
| hot_primary_mkt  | base_momentum  | 192 | 0.323 |      0.033 |              0.224 |
| hot_primary_mkt  | catboost       | 192 | 0.261 |      0.131 |              0.224 |
| hot_primary_mkt  | ens_mean_all   | 192 | 0.262 |      0.085 |              0.224 |
| hot_primary_mkt  | ens_top3_inner | 192 | 0.261 |      0.100 |              0.224 |
| hot_primary_mkt  | ridge          | 192 | 0.259 |      0.097 |              0.224 |
| vix<18           | base_mean      | 227 | 0.233 |      0.095 |              0.208 |
| vix<18           | base_momentum  | 227 | 0.280 |     -0.033 |              0.208 |
| vix<18           | catboost       | 227 | 0.242 |      0.039 |              0.208 |
| vix<18           | ens_mean_all   | 227 | 0.243 |      0.010 |              0.208 |
| vix<18           | ens_top3_inner | 227 | 0.241 |      0.022 |              0.208 |
| vix<18           | ridge          | 227 | 0.238 |      0.089 |              0.208 |
| vix>=18          | base_mean      |  67 | 0.235 |     -0.032 |              0.198 |
| vix>=18          | base_momentum  |  67 | 0.280 |      0.211 |              0.198 |
| vix>=18          | catboost       |  67 | 0.248 |      0.240 |              0.198 |
| vix>=18          | ens_mean_all   |  67 | 0.242 |      0.196 |              0.198 |
| vix>=18          | ens_top3_inner |  67 | 0.245 |      0.195 |              0.198 |
| vix>=18          | ridge          |  67 | 0.235 |      0.041 |              0.198 |

### Reliability P(gain>0), champion

| bin     |   n |   mean_predicted |   observed_rate |
|:--------|----:|-----------------:|----------------:|
| 0.2-0.4 |   9 |            0.373 |           0.556 |
| 0.4-0.6 |  65 |            0.521 |           0.692 |
| 0.6-0.8 | 141 |            0.696 |           0.695 |
| 0.8-1.0 |  79 |            0.872 |           0.633 |

### Ensemble members chosen per year (inner validation)

|   year |   n_train |   n_test | top3                                         |
|-------:|----------:|---------:|:---------------------------------------------|
|   2015 |       124 |       21 | ['extra_trees', 'catboost', 'random_forest'] |
|   2016 |       145 |       26 | ['extra_trees', 'catboost', 'random_forest'] |
|   2017 |       171 |       38 | ['extra_trees', 'random_forest', 'ridge']    |
|   2018 |       209 |       24 | ['random_forest', 'lightgbm', 'catboost']    |
|   2019 |       233 |       15 | ['catboost', 'lightgbm', 'extra_trees']      |
|   2020 |       248 |       14 | ['catboost', 'lightgbm', 'extra_trees']      |
|   2021 |       262 |       62 | ['ridge', 'random_forest', 'catboost']       |
|   2022 |       324 |       37 | ['xgboost', 'catboost', 'random_forest']     |
|   2023 |       359 |       57 | ['xgboost', 'ridge', 'random_forest']        |

## Backtest B_open

### Pooled out-of-sample (2015-2023)

| model          |   n |   mae |   rmse |   r2_oos_vs_mean |   spearman |   direction_acc |   top_quintile_mean_gain |   bottom_quintile_mean_gain |
|:---------------|----:|------:|-------:|-----------------:|-----------:|----------------:|-------------------------:|----------------------------:|
| ens_mean_all   | 294 | 0.144 |  0.247 |            0.554 |      0.784 |           0.772 |                    0.668 |                      -0.037 |
| random_forest  | 294 | 0.144 |  0.246 |            0.560 |      0.774 |           0.745 |                    0.671 |                      -0.035 |
| lightgbm       | 294 | 0.146 |  0.250 |            0.543 |      0.785 |           0.772 |                    0.649 |                      -0.039 |
| ens_top3_inner | 294 | 0.146 |  0.249 |            0.547 |      0.779 |           0.765 |                    0.659 |                      -0.038 |
| catboost       | 294 | 0.147 |  0.255 |            0.527 |      0.767 |           0.779 |                    0.624 |                      -0.031 |
| extra_trees    | 294 | 0.147 |  0.252 |            0.537 |      0.765 |           0.718 |                    0.614 |                      -0.028 |
| hist_gb        | 294 | 0.151 |  0.254 |            0.530 |      0.765 |           0.741 |                    0.642 |                      -0.022 |
| xgboost        | 294 | 0.152 |  0.256 |            0.521 |      0.778 |           0.786 |                    0.641 |                      -0.035 |
| base_sub_ols   | 294 | 0.154 |  0.258 |            0.514 |      0.775 |           0.769 |                    0.699 |                      -0.024 |
| ridge          | 294 | 0.155 |  0.259 |            0.512 |      0.727 |           0.755 |                    0.581 |                      -0.029 |
| base_mean      | 294 | 0.233 |  0.370 |            0.000 |      0.068 |           0.673 |                    0.172 |                       0.111 |
| base_zero      | 294 | 0.245 |  0.410 |           -0.223 |    nan     |           0.327 |                    0.262 |                       0.111 |
| base_momentum  | 294 | 0.279 |  0.384 |           -0.073 |      0.033 |           0.656 |                    0.255 |                       0.153 |

### Probabilities

| event      | method             |   n |   base_rate |   brier |   brier_skill_vs_climatology |   ece |
|:-----------|:-------------------|----:|------------:|--------:|-----------------------------:|------:|
| gain_gt_0  | champion_conformal | 294 |       0.673 |   0.149 |                        0.332 | 0.056 |
| gain_gt_0  | climatology        | 294 |       0.673 |   0.223 |                        0.000 | 0.048 |
| gain_gt_0  | logit_direct       | 294 |       0.673 |   0.172 |                        0.229 | 0.111 |
| gain_gt_10 | champion_conformal | 294 |       0.459 |   0.117 |                        0.549 | 0.076 |
| gain_gt_10 | climatology        | 294 |       0.459 |   0.261 |                        0.000 | 0.111 |
| gain_gt_20 | champion_conformal | 294 |       0.347 |   0.100 |                        0.602 | 0.052 |
| gain_gt_20 | climatology        | 294 |       0.347 |   0.250 |                        0.000 | 0.154 |
| gain_gt_30 | champion_conformal | 294 |       0.272 |   0.096 |                        0.558 | 0.056 |
| gain_gt_30 | climatology        | 294 |       0.272 |   0.217 |                        0.000 | 0.142 |

### 80% interval coverage

| method             |   nominal |   empirical_coverage |   median_width_simple_return |   n |
|:-------------------|----------:|---------------------:|-----------------------------:|----:|
| champion_conformal |     0.800 |                0.752 |                        0.345 | 294 |
| climatology        |     0.800 |                0.643 |                        0.478 | 294 |

### By year (MAE / Spearman)

            mae                                                                             spearman                                                         
model base_mean base_momentum base_sub_ols catboost ens_mean_all ens_top3_inner  ridge base_momentum base_sub_ols catboost ens_mean_all ens_top3_inner  ridge
year                                                                                                                                                         
2015      0.126         0.123        0.067    0.072        0.073          0.074  0.091        -0.019        0.805    0.687        0.739          0.730  0.649
2016      0.133         0.168        0.097    0.103        0.093          0.096  0.098        -0.183        0.664    0.640        0.693          0.688  0.537
2017      0.241         0.288        0.152    0.165        0.163          0.161  0.182        -0.103        0.848    0.769        0.806          0.801  0.676
2018      0.171         0.249        0.102    0.109        0.100          0.101  0.110        -0.255        0.663    0.730        0.714          0.755  0.616
2019      0.198         0.200        0.098    0.092        0.091          0.097  0.105        -0.074        0.886    0.946        0.964          0.961  0.861
2020      0.461         0.508        0.295    0.246        0.236          0.233  0.232        -0.007        0.684    0.763        0.789          0.793  0.802
2021      0.335         0.405        0.226    0.215        0.214          0.214  0.233        -0.159        0.817    0.800        0.804          0.797  0.731
2022      0.135         0.180        0.103    0.090        0.088          0.088  0.108        -0.125        0.537    0.501        0.531          0.482  0.474
2023      0.247         0.285        0.168    0.153        0.149          0.160  0.146        -0.082        0.768    0.767        0.771          0.769  0.781

### By regime

| regime           | model          |   n |   mae |   spearman |   mean_actual_gain |
|:-----------------|:---------------|----:|------:|-----------:|-------------------:|
| cool_primary_mkt | base_mean      | 102 | 0.194 |      0.051 |              0.174 |
| cool_primary_mkt | base_momentum  | 102 | 0.199 |     -0.034 |              0.174 |
| cool_primary_mkt | base_sub_ols   | 102 | 0.124 |      0.745 |              0.174 |
| cool_primary_mkt | catboost       | 102 | 0.128 |      0.722 |              0.174 |
| cool_primary_mkt | ens_mean_all   | 102 | 0.121 |      0.747 |              0.174 |
| cool_primary_mkt | ens_top3_inner | 102 | 0.123 |      0.737 |              0.174 |
| cool_primary_mkt | ridge          | 102 | 0.129 |      0.676 |              0.174 |
| hot_primary_mkt  | base_mean      | 192 | 0.254 |      0.096 |              0.224 |
| hot_primary_mkt  | base_momentum  | 192 | 0.321 |      0.042 |              0.224 |
| hot_primary_mkt  | base_sub_ols   | 192 | 0.169 |      0.809 |              0.224 |
| hot_primary_mkt  | catboost       | 192 | 0.158 |      0.786 |              0.224 |
| hot_primary_mkt  | ens_mean_all   | 192 | 0.156 |      0.802 |              0.224 |
| hot_primary_mkt  | ens_top3_inner | 192 | 0.159 |      0.798 |              0.224 |
| hot_primary_mkt  | ridge          | 192 | 0.169 |      0.756 |              0.224 |
| vix<18           | base_mean      | 227 | 0.233 |      0.095 |              0.208 |
| vix<18           | base_momentum  | 227 | 0.278 |     -0.029 |              0.208 |
| vix<18           | base_sub_ols   | 227 | 0.155 |      0.785 |              0.208 |
| vix<18           | catboost       | 227 | 0.149 |      0.777 |              0.208 |
| vix<18           | ens_mean_all   | 227 | 0.146 |      0.791 |              0.208 |
| vix<18           | ens_top3_inner | 227 | 0.149 |      0.787 |              0.208 |
| vix<18           | ridge          | 227 | 0.157 |      0.728 |              0.208 |
| vix>=18          | base_mean      |  67 | 0.235 |     -0.032 |              0.198 |
| vix>=18          | base_momentum  |  67 | 0.282 |      0.196 |              0.198 |
| vix>=18          | base_sub_ols   |  67 | 0.150 |      0.722 |              0.198 |
| vix>=18          | catboost       |  67 | 0.141 |      0.754 |              0.198 |
| vix>=18          | ens_mean_all   |  67 | 0.137 |      0.761 |              0.198 |
| vix>=18          | ens_top3_inner |  67 | 0.136 |      0.754 |              0.198 |
| vix>=18          | ridge          |  67 | 0.150 |      0.724 |              0.198 |

### Reliability P(gain>0), champion

| bin     |   n |   mean_predicted |   observed_rate |
|:--------|----:|-----------------:|----------------:|
| 0.0-0.2 |   3 |            0.179 |           0.333 |
| 0.2-0.4 |  48 |            0.312 |           0.208 |
| 0.4-0.6 |  64 |            0.493 |           0.531 |
| 0.6-0.8 |  43 |            0.713 |           0.628 |
| 0.8-1.0 | 136 |            0.960 |           0.926 |

### Ensemble members chosen per year (inner validation)

|   year |   n_train |   n_test | top3                                        |
|-------:|----------:|---------:|:--------------------------------------------|
|   2015 |       124 |       21 | ['random_forest', 'xgboost', 'extra_trees'] |
|   2016 |       145 |       26 | ['random_forest', 'extra_trees', 'xgboost'] |
|   2017 |       171 |       38 | ['lightgbm', 'catboost', 'random_forest']   |
|   2018 |       209 |       24 | ['random_forest', 'hist_gb', 'catboost']    |
|   2019 |       233 |       15 | ['lightgbm', 'random_forest', 'hist_gb']    |
|   2020 |       248 |       14 | ['lightgbm', 'random_forest', 'hist_gb']    |
|   2021 |       262 |       62 | ['xgboost', 'random_forest', 'catboost']    |
|   2022 |       324 |       37 | ['lightgbm', 'catboost', 'random_forest']   |
|   2023 |       361 |       57 | ['lightgbm', 'catboost', 'xgboost']         |

## Backtest B_open_excl_suspect

### Pooled out-of-sample (2015-2023)

| model          |   n |   mae |   rmse |   r2_oos_vs_mean |   spearman |   direction_acc |   top_quintile_mean_gain |   bottom_quintile_mean_gain |
|:---------------|----:|------:|-------:|-----------------:|-----------:|----------------:|-------------------------:|----------------------------:|
| random_forest  | 278 | 0.149 |  0.251 |            0.557 |      0.781 |           0.759 |                    0.679 |                      -0.027 |
| ens_mean_all   | 278 | 0.149 |  0.254 |            0.547 |      0.790 |           0.791 |                    0.681 |                      -0.036 |
| ens_top3_inner | 278 | 0.152 |  0.258 |            0.534 |      0.785 |           0.784 |                    0.669 |                      -0.030 |
| catboost       | 278 | 0.153 |  0.260 |            0.526 |      0.783 |           0.817 |                    0.650 |                      -0.039 |
| extra_trees    | 278 | 0.153 |  0.260 |            0.526 |      0.771 |           0.748 |                    0.614 |                      -0.027 |
| lightgbm       | 278 | 0.155 |  0.257 |            0.537 |      0.776 |           0.788 |                    0.654 |                      -0.029 |
| xgboost        | 278 | 0.155 |  0.265 |            0.506 |      0.787 |           0.802 |                    0.628 |                      -0.040 |
| base_sub_ols   | 278 | 0.158 |  0.263 |            0.516 |      0.784 |           0.799 |                    0.707 |                      -0.026 |
| hist_gb        | 278 | 0.159 |  0.260 |            0.525 |      0.769 |           0.766 |                    0.642 |                      -0.029 |
| ridge          | 278 | 0.160 |  0.266 |            0.503 |      0.731 |           0.763 |                    0.579 |                      -0.031 |
| base_mean      | 278 | 0.242 |  0.378 |            0.000 |      0.054 |           0.712 |                    0.182 |                       0.117 |
| base_zero      | 278 | 0.260 |  0.421 |           -0.245 |    nan     |           0.288 |                    0.276 |                       0.117 |
| base_momentum  | 278 | 0.283 |  0.390 |           -0.067 |      0.034 |           0.691 |                    0.252 |                       0.161 |

### Probabilities

| event      | method             |   n |   base_rate |   brier |   brier_skill_vs_climatology |   ece |
|:-----------|:-------------------|----:|------------:|--------:|-----------------------------:|------:|
| gain_gt_0  | champion_conformal | 278 |       0.712 |   0.138 |                        0.342 | 0.052 |
| gain_gt_0  | climatology        | 278 |       0.712 |   0.210 |                        0.000 | 0.033 |
| gain_gt_0  | logit_direct       | 278 |       0.712 |   0.159 |                        0.243 | 0.106 |
| gain_gt_10 | champion_conformal | 278 |       0.486 |   0.119 |                        0.545 | 0.070 |
| gain_gt_10 | climatology        | 278 |       0.486 |   0.261 |                        0.000 | 0.105 |
| gain_gt_20 | champion_conformal | 278 |       0.367 |   0.105 |                        0.591 | 0.045 |
| gain_gt_20 | climatology        | 278 |       0.367 |   0.258 |                        0.000 | 0.156 |
| gain_gt_30 | champion_conformal | 278 |       0.288 |   0.103 |                        0.542 | 0.045 |
| gain_gt_30 | climatology        | 278 |       0.288 |   0.225 |                        0.000 | 0.161 |

### 80% interval coverage

| method             |   nominal |   empirical_coverage |   median_width_simple_return |   n |
|:-------------------|----------:|---------------------:|-----------------------------:|----:|
| champion_conformal |     0.800 |                0.741 |                        0.367 | 278 |
| climatology        |     0.800 |                0.647 |                        0.557 | 278 |

## Backtest B_close

### Pooled out-of-sample (2015-2023)

| model          |   n |   mae |   rmse |   r2_oos_vs_mean |   spearman |   direction_acc |   top_quintile_mean_gain |   bottom_quintile_mean_gain |
|:---------------|----:|------:|-------:|-----------------:|-----------:|----------------:|-------------------------:|----------------------------:|
| base_sub_ols   | 294 | 0.167 |  0.276 |            0.510 |      0.749 |           0.745 |                    0.695 |                      -0.019 |
| random_forest  | 294 | 0.172 |  0.284 |            0.481 |      0.718 |           0.731 |                    0.653 |                      -0.019 |
| extra_trees    | 294 | 0.172 |  0.287 |            0.469 |      0.718 |           0.759 |                    0.630 |                      -0.023 |
| ens_mean_all   | 294 | 0.175 |  0.288 |            0.464 |      0.714 |           0.728 |                    0.666 |                      -0.024 |
| ens_top3_inner | 294 | 0.175 |  0.289 |            0.460 |      0.709 |           0.745 |                    0.616 |                      -0.017 |
| catboost       | 294 | 0.180 |  0.295 |            0.438 |      0.697 |           0.752 |                    0.628 |                      -0.009 |
| xgboost        | 294 | 0.182 |  0.295 |            0.438 |      0.700 |           0.728 |                    0.668 |                      -0.016 |
| lightgbm       | 294 | 0.186 |  0.299 |            0.423 |      0.681 |           0.728 |                    0.639 |                      -0.012 |
| ridge          | 294 | 0.188 |  0.305 |            0.401 |      0.640 |           0.731 |                    0.594 |                      -0.007 |
| hist_gb        | 294 | 0.188 |  0.297 |            0.429 |      0.674 |           0.724 |                    0.650 |                       0.006 |
| base_mean      | 294 | 0.246 |  0.394 |            0.000 |      0.054 |           0.701 |                    0.178 |                       0.127 |
| base_zero      | 294 | 0.263 |  0.432 |           -0.203 |    nan     |           0.299 |                    0.275 |                       0.127 |
| base_momentum  | 294 | 0.289 |  0.407 |           -0.068 |      0.033 |           0.677 |                    0.256 |                       0.180 |

### Probabilities

| event      | method             |   n |   base_rate |   brier |   brier_skill_vs_climatology |   ece |
|:-----------|:-------------------|----:|------------:|--------:|-----------------------------:|------:|
| gain_gt_0  | champion_conformal | 294 |       0.701 |   0.176 |                        0.180 | 0.103 |
| gain_gt_0  | climatology        | 294 |       0.701 |   0.214 |                        0.000 | 0.069 |
| gain_gt_0  | logit_direct       | 294 |       0.701 |   0.178 |                        0.172 | 0.088 |
| gain_gt_10 | champion_conformal | 294 |       0.527 |   0.152 |                        0.407 | 0.076 |
| gain_gt_10 | climatology        | 294 |       0.527 |   0.256 |                        0.000 | 0.084 |
| gain_gt_20 | champion_conformal | 294 |       0.391 |   0.130 |                        0.465 | 0.085 |
| gain_gt_20 | climatology        | 294 |       0.391 |   0.244 |                        0.000 | 0.072 |
| gain_gt_30 | champion_conformal | 294 |       0.269 |   0.117 |                        0.411 | 0.091 |
| gain_gt_30 | climatology        | 294 |       0.269 |   0.198 |                        0.000 | 0.039 |

### 80% interval coverage

| method             |   nominal |   empirical_coverage |   median_width_simple_return |   n |
|:-------------------|----------:|---------------------:|-----------------------------:|----:|
| champion_conformal |     0.800 |                0.816 |                        0.529 | 294 |
| climatology        |     0.800 |                0.850 |                        0.743 | 294 |

## SHAP importance, stage A (LightGBM, all data; descriptive only)

| feature                  |   mean_abs_shap | direction   |
|:-------------------------|----------------:|:------------|
| roa_0                    |           0.039 | +           |
| pat_margin_1             |           0.028 | +           |
| log_issue_size_cr        |           0.019 | -           |
| vix_prev_month_close     |           0.019 | -           |
| recent_ipo_count_90d     |           0.016 | +           |
| rev_growth_01            |           0.014 | +           |
| log_retail_min_amount    |           0.012 | +           |
| price_band_width         |           0.012 | -           |
| log_issue_price          |           0.012 | -           |
| nifty50_chg_prev_month   |           0.012 | +           |
| asset_growth_01          |           0.012 | +           |
| recent_ipo_mean_gain_90d |           0.012 | +           |
| recent_ipo_pos_rate_90d  |           0.012 | +           |
| rev_growth_12            |           0.010 | -           |
| ofs_fraction             |           0.009 | +           |

## SHAP importance, stage B (LightGBM, all data; descriptive only)

| feature                    |   mean_abs_shap | direction   |
|:---------------------------|----------------:|:------------|
| log1p_sub_total_final      |           0.123 | +           |
| log1p_sub_total_day2       |           0.015 | +           |
| log1p_sub_qib_day2         |           0.013 | +           |
| recent_ipo_mean_gain_90d   |           0.012 | -           |
| log1p_sub_retail_day1      |           0.012 | +           |
| log1p_sub_retail_day2      |           0.010 | +           |
| roa_0                      |           0.010 | +           |
| nifty50_chg_prev_day       |           0.009 | +           |
| recent_ipo_median_gain_90d |           0.007 | -           |
| log1p_sub_nii_day2         |           0.006 | -           |
| ofs_fraction               |           0.006 | +           |
| log1p_sub_nii_day1         |           0.005 | -           |
| pat_margin_1               |           0.005 | -           |
| asset_growth_01            |           0.005 | +           |
| log_issue_size_cr          |           0.005 | -           |