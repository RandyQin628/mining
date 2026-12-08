# 第三层：云端纯标准库双机理过程预警与坡面拓扑融合引擎（`algorithms/` · V2.0）

本目录基于 **100% 纯 Python 标准库（零 NumPy/SciPy 依赖）**实现面向矿山采动滑坡、工业广场边坡与外排土场的确定性白盒预警核心算法（详见 [07-端边云三层V2算法冻结选型规格书.md](file:///e:/mining/docs/07-%E7%AB%AF%E8%BE%B9%E4%BA%91%E4%B8%89%E5%B1%82V2%E7%AE%97%E6%B3%95%E5%86%BB%E7%BB%93%E9%80%89%E5%9E%8B%E8%A7%84%E6%A0%BC%E4%B9%A6.md)）：

1. **[soil_dump_warning.py](file:///e:/mining/algorithms/soil_dump_warning.py) —— 土岩/广场/外排土场蠕变预警模型（C1 · V2.0）**：
   - **连续时间变频平滑 $\alpha(\Delta t), \beta(\Delta t)$ + 断网补传乱序重排**：采用物理时间常数 $\tau_s=450\text{ s}, \tau_v=600\text{ s}$ 适配 `1800 s ↔ 10 s` 变频；遇到 `epoch_s < prev_epoch_s` 乱序补传帧自动按采集时间重排重算，消除速率尖峰；
   - **多机理耦合**：SKLGP 改进切线角 $T$（强制最小基准速率下限 $\bar{v}_{\min}$ + `min_activation_disp_mm` 净变形启动锁）+ GroundProbe 无量纲速度比 `VR` + SKLGP 2025 速度极小值 `OOA` 锚定 + 二维连续降雨收紧矩阵 $\kappa_{\text{rain}}(R_e, I_{1h}) \in [0.85, 1.00]$；
   - **外排土场 3D GNSS 矢量倾角 $\theta_{\text{vec}}$ 与坡脚隆起 $\Delta Z>0$ 剥离**：区分良性垂向自重压密沉降（锁定 `≤ YELLOW`）与剪切滑移/坡脚剪出隆起；
   - **法务防火墙**：`to_mine_public_dict()` 彻底剥离任何倒计时/$1/v$ 字段；`to_expert_review_dict()` 仅在 `role=expert` 内部隔离开放 OOA 锚定 `Huber (IRLS) + 确定性 RANSAC` 抗差 $1/v$ 趋势与脆性下凹乐观滞后提示。
2. **[karst_brittle_warning.py](file:///e:/mining/algorithms/karst_brittle_warning.py) —— 西南喀斯特采动硬岩三因子双轨模型（C2 · V2.0）**：
   - 耦合网关爆破否决后的天然微破裂频次 `ms_event_cnt`、微位移单调张开速率与 `0.1 Hz` 自振频率 `dom_freq_hz`（自动过滤 `0.0` 静默拒采哨兵）；
   - 建立 `0–23` 时分时段 7 日中位基线：**单因子慢退化通道**需同小时段下降 `≥15%` 且跨正午 `≥24 h` 不回弹升 `YELLOW`（屏蔽夜间降温假警）；**多因子凌晨快速脆断旁路**在 `f0` 降 `≥12%` 并发微破裂群与微张开时免 24 h 等待直通 `ORANGE/RED`，并向专家端提供 $|\Delta f_0|\times V$ 辅助指标。
3. **[slope_spatial_fusion.py](file:///e:/mining/algorithms/slope_spatial_fusion.py) —— 坡面有向拓扑空间投票与 `Masked` 屏蔽仲裁器（V2.0）**：
   - 实现后缘→中部→坡脚（`CROWN -> MID -> TOE`）确定性空间协同投票、CSIRO TARP 后果分区权重（`HIGH/MEDIUM/LOW`）、Reutech `Masked` 施工屏蔽态（全量归档、外部告警归零）及孤立单点冲突留痕，同时保留临滑断线、极值速率及 C2 三因子全命中的单点生命安全直通权。
