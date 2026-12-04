# 第三层：云端双机理过程预警引擎（`algorithms/`）

本目录实现面向矿山采动滑坡、工业广场边坡与外排土场的确定性白盒过程预警核心算法：

1. **[soil_dump_warning.py](file:///e:/mining/algorithms/soil_dump_warning.py) —— 土岩/碎裂岩土与排土场蠕变预警模型（C1）**：
   - Holt 双指数平滑滤除昼夜钢丝温漂 $\rightarrow$ 自动标定等速变形速率并强制施加 **最小基准下限 $\bar{v}_{\min}$（防稳定期除零假警）**；
   - SKLGP 改进切线角 $T$ 实时解算 + `0.2 mm` 雨量计有效前期降雨衰减 $R_e = \sum \alpha^k R_k$ 动态前移黄/橙预警门槛；
   - **累计净变形启动门槛硬锁（`min_activation_disp_mm`）**：净张开量未越过门槛前严禁触发切线角橙/红警报；
   - **法务防火墙**：`to_mine_public_dict()` 彻底剥离 `Fukuzono 1/v` 失稳时间外推字段，仅 `to_expert_review_dict()` 向后台内部地质工程师开放收敛诊断指标。
2. **[karst_brittle_warning.py](file:///e:/mining/algorithms/karst_brittle_warning.py) —— 西南喀斯特采动硬岩“微动破裂 + 微位移”双因子模型（C2）**：
   - 消费 V1.1 协议预留的 `ms_event_cnt`（经网关否决爆破后的天然微破裂频次）与微位移单调张开速率，捕捉深部锁固岩桥加速剪断前兆。
