# 嵌入式固件与网关边缘算法内核（`firmware/` · V2.0）

本目录承载纯 ANSI C99（`-std=c99 -O2 -Wall -Wextra -Werror` 零警告原生编译通过、零 `malloc` 动态内存分配）三层端-边核心代码：

- **端-边-云冻结协议契约（`protocol/`，`V1.1` 36 字节小端零扩字节 V2.0 扩展帧）**：
  - [lora_frame_protocol.h](file:///e:/mining/firmware/protocol/lora_frame_protocol.h) / [lora_frame_protocol.c](file:///e:/mining/firmware/protocol/lora_frame_protocol.c)：保持 `sizeof == 36 B` 不变，启用 `ext_flags[4]`（`0.1 Hz / 0.5 Hz` 双量程主频，含 `0x00` 静默拒采哨兵）、`ext_flags[5]`（`tx_delay_ms` 相对延时复用，供网关无绝对对时回推爆破起震时刻）、`ext_flags[6]`（`ENV_SAG_SUSPECT` 低温覆冰/风振仅提示诊断位）；内置整点 Semtech SX126x 占空时长计算 `xf_calc_lora_airtime_ms()` 与工信部 52 号文 `470–510 MHz / ≤17 dBm / BW=125 kHz 仅允许 SF7–SF10 (≤494 ms)` 硬锁校验；支持 `DZ/T 0450` 下行调频解析与云端应用层 ACK 解析 `xf_parse_cloud_ack_json()`。
- **第一层：坡面一体机 C99 固件核（`xf_cm500/`，目标 `STM32L431` 零堆内存 `<4 KB RAM`）**：
  - [blast_filter_mcu.h](file:///e:/mining/firmware/xf_cm500/blast_filter_mcu.h) / [blast_filter_mcu.c](file:///e:/mining/firmware/xf_cm500/blast_filter_mcu.c)：适配 `ADXL355` 原生硬件抗混叠双率（`62.5 Hz / 250 Hz`，`fs_hz` 参数化兼容 `50/200 Hz`）、Flash 常驻表原地 256 点周期 Hann RFFT + 3 点对数抛物线插值 + `Brienz 2025` 静默门控、$O(1)$ 递归 `STA/LTA`（含 `0.5 s` 预热）与 `tx_delay_ms` 提取、6 维 4 分支规则树（新增 `EVT_HAUL_TRUCK_NOISE` `0.3–7.5 Hz` 重卡抑制）、5 点编码器中值滤波及 MCU 出厂校准温度覆冰诊断位。
  - [adaptive_fsm.h](file:///e:/mining/firmware/xf_cm500/adaptive_fsm.h) / [adaptive_fsm.c](file:///e:/mining/firmware/xf_cm500/adaptive_fsm.c)：五级自适应变频状态机与防拉断物理前兆分类。
- **第二层：片区网关算法内核（`xf_gw08/`，芯片无关层 + 板级抽象层，适配 `STM32U585VIT6` 与 `Jetson Nano` HIL）**：
  - [gw_hal_port.h](file:///e:/mining/firmware/xf_gw08/gw_hal_port.h)：解耦桌面 Linux HIL（`Jetson Nano aarch64` / Windows MinGW）与量产 `XF-GW08 (STM32U585VIT6)`，抽象 `hal_rsa_encrypt()`（软算 `mbedTLS` $\leftrightarrow$ 硬算 `PKA`）与有线/无线统一测点结构。
  - [gw_gnss_akf.h](file:///e:/mining/firmware/xf_gw08/gw_gnss_akf.h) / [gw_gnss_akf.c](file:///e:/mining/firmware/xf_gw08/gw_gnss_akf.c)：2 维连续时间变频归一化 `CT-IGG3-AKF`（`sizeof <= 512 B`，抗 `180×` 变频与多路径跳点，预留 V2.5 有界 `Singer-OU IMM-KF` 扩展槽）。
  - [gw_thermal_rls.h](file:///e:/mining/firmware/xf_gw08/gw_thermal_rls.h) / [gw_thermal_rls.c](file:///e:/mining/firmware/xf_gw08/gw_thermal_rls.c)：一阶差分新息门控 `Diff-RLS`（`sizeof <= 256 B`，仅扣除 24h+12h 零均值周期温漂，避免定速蠕变死锁且不吞噬加速趋势）。
  - [gw_blast_correlator.h](file:///e:/mining/firmware/xf_gw08/gw_blast_correlator.h) / [gw_blast_correlator.c](file:///e:/mining/firmware/xf_gw08/gw_blast_correlator.c)：`tx_delay_ms` 回推 `±300 ms` 多节点同步爆破否决 + 在线双侧 3 帧中位 `BLAST_STEP` 剥离 + 爆后单侧 `CUSUM` 活化监测 + `LPTIM1` 7 日滚动雨量环 + 断网本地 120 dB 声光投票/双模态极值兜底（`sizeof <= 4096 B`）。
  - [gw_flash_spooler.h](file:///e:/mining/firmware/xf_gw08/gw_flash_spooler.h) / [gw_flash_spooler.c](file:///e:/mining/firmware/xf_gw08/gw_flash_spooler.c)：强制云端应用层 `msg_id` ACK 两阶段提交删除的双优先级掉电续传队列与 `矿安综〔2023〕59号` JSON 封装。
- **自动化验证与 V2.0 量化回测套件（`tests/`）**：
  - [run_v2_benchmark_harness.py](file:///e:/mining/firmware/tests/run_v2_benchmark_harness.py)：编译全量 7 份 C99 源码至 `xf_v2_bench.dll`，执行 B1–B7 七大对抗剧本 **19 项 V2.0 量化红线硬卡控**（对比已冻结的 [v1_baseline_metrics.json](file:///e:/mining/firmware/tests/v1_baseline_metrics.json)）。
  - [run_stage1_full_suite.py](file:///e:/mining/firmware/tests/run_stage1_full_suite.py)：编译全量 5 份网关 C99 源码至 `xf_gw08_stage1.dll`，联合云端引擎完成四条硬约束与四大剧本压测。
  - [test_stage2_e2e.py](file:///e:/mining/firmware/tests/test_stage2_e2e.py)：端到端验证 FastAPI/WebSocket、四页零外链控制台、法务角色隔离、59 号文加解密、空间拓扑融合与 `Masked` 屏蔽。
