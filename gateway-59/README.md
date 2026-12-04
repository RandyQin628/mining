# `gateway-59` — 实时双规加密转换、云端应用层 ACK 与四剧本编排后端

承载阶段 2 完整实时后端能力（`FastAPI + SQLite WAL + paho-mqtt + cryptography`）：

1. **云端应用层 `cloud_ack` 闭环**：基于 `msg_id` 唯一键幂等落库后立即回发 `{"cmd":"cloud_ack","msg_id":...,"status":"ok"}`，驱动网关 `gw_flash_spooler` 二阶段删除，彻底杜绝 4G DTU 透传静默丢包。
2. **`矿安综〔2023〕59号` 与 `DZ/T 0450—2023` 双规管道（`crypto_ka59.py`）**：
   - 18 位统一社会信用代码 + 边坡分区码（`01`/`02`）+ 传感器类型码自动生成；
   - `collect_time <= upload_time` 时钟防倒挂强校验；
   - `JSON -> Gzip 无损压缩 -> AES-256-GCM + RSA-2048 OAEP (SHA-256)` 数字信封封装与私钥往返验签自检；
   - `DZ/T 0450—2023` `0=红..3=蓝` 告警码映射与 `$cmd=setsensortime` / `$cmd=broadcast` 下行指令自动生成。
3. **法务硬隔离审计存储（`audit_store.py`）**：当 `role=mine` 时物理剥离 `expert_1v_json`，且全链路不存储、不输出任何失稳剩余小时数倒计时。
4. **一键 MQTT 环境切换（`mqtt_config.json` / `mqtt_settings.py`）**：支持在开发默认 `broker.emqx.io` 与矿方/路演私有加密 Broker 间热切换，断网环境自动降级为纯本地离线沙盒模式。
