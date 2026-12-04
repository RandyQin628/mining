# 嵌入式固件与网关边缘算法内核（`firmware/`）

本目录承载纯 ANSI C99（`-std=c99 -Wall -Wextra -Werror` 零警告原生编译通过、零 `malloc` 动态内存分配）核心代码：

- **端-边-云冻结协议契约（`protocol/`，`V1.1` 36 字节小端紧凑帧）**：
  - [lora_frame_protocol.h](file:///e:/mining/firmware/protocol/lora_frame_protocol.h) / [lora_frame_protocol.c](file:///e:/mining/firmware/protocol/lora_frame_protocol.c)：36B 小端字节级编解码（含 `CRC-16/MODBUS`、`uint8_t` 定点尾波衰减比 `decay_ratio_pct`、`uint16_t` 天然微破裂计数 `ms_event_cnt` 占位）、`DZ/T 0450` 下行调频指令解析，以及**云端应用层 ACK 解析器 `xf_parse_cloud_ack_json()`**。
- **第二层：片区网关算法内核（`xf_gw08/`，芯片无关层 + 板级抽象层）**：
  - [gw_hal_port.h](file:///e:/mining/firmware/xf_gw08/gw_hal_port.h)：解耦安富莱 `STM32-V7 (STM32H743)` 与量产 `XF-GW08 (STM32U585)`，抽象 `hal_rsa_encrypt()`（软算 `mbedTLS` $\leftrightarrow$ 硬算 `PKA`）与有线/无线统一测点结构。
  - [gw_blast_correlator.h](file:///e:/mining/firmware/xf_gw08/gw_blast_correlator.h) / [gw_blast_correlator.c](file:///e:/mining/firmware/xf_gw08/gw_blast_correlator.c)：多节点时空一致性爆破否决、计划放炮时间窗、**`BLAST_STEP` 爆破松动永久小台阶速率剥离**，以及不依赖主机倾角变化的物理前兆断线声光熔断器。
  - [gw_gnss_akf.h](file:///e:/mining/firmware/xf_gw08/gw_gnss_akf.h) / [gw_gnss_akf.c](file:///e:/mining/firmware/xf_gw08/gw_gnss_akf.c)：`W = 11..15` 滑动 Hampel-MAD 抗多路径野值门控 + Bar-Shalom 滑动新息和自适应卡尔曼滤波（`AKF`）。
  - [gw_flash_spooler.h](file:///e:/mining/firmware/xf_gw08/gw_flash_spooler.h) / [gw_flash_spooler.c](file:///e:/mining/firmware/xf_gw08/gw_flash_spooler.c)：**强制云端应用层 `msg_id` ACK 两阶段提交删除**的双优先级掉电续传队列（严防 `E840-TTL` 透传假发送丢包）与 `矿安综〔2023〕59号` JSON 封装。
- **第一层：坡面一体机参考模块（`xf_cm500/`）**：
  - [blast_filter_mcu.c](file:///e:/mining/firmware/xf_cm500/blast_filter_mcu.c) / [adaptive_fsm.c](file:///e:/mining/firmware/xf_cm500/adaptive_fsm.c)。
- **原生 C99 动态库编译与四剧本全链路验证（`tests/`）**：
  - [run_stage1_full_suite.py](file:///e:/mining/firmware/tests/run_stage1_full_suite.py)：调用本地 `gcc` 编译真实 C99 动态库并联合云端 Python 引擎完成四条硬约束与四大剧本压测。
