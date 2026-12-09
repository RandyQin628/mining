# 阶段七：NVIDIA Jetson Nano (`aarch64`) 纯 C99 桌面无线 HIL 实机联调手册

本目录提供面向 **`NVIDIA Jetson Nano (Ubuntu 18.04 / L4T R32.5.1 / aarch64)` + `E22-400T22D` + `E22-400T22U` + `E840-TTL 4G`** 的全闭环实机联调工程包。

```text
[Windows PC: pc_node_lora_tx.py + C99 DLL]
    │ USB COM口 (9600 8N1, 36B V1.1/V2.0 二进制帧)
    ▼
[E22-400T22U @ 486.125 MHz (CH=76), 17 dBm (≤50 mW)]
    ┆   <<< 真实 470-510 MHz LoRa 无线空口 >>>
    ▼
[E22-400T22D -> USB-TTL -> Jetson Nano /dev/ttyUSB0 (9600 8N1)]
    ▼
[Jetson Nano: xf_gw08_hil_daemon (纯 ANSI C99, 零 Python 依赖)]
    ├─ 36B 字节流防丢帧重同步 + CRC-16/MODBUS 校验
    ├─ gw_blast_correlator.c (`tx_delay_ms` ±300ms 多点爆破否决 + BLAST_STEP + 离线<5ms声光熔断)
    ├─ gw_gnss_akf.c (`CT-IGG3-AKF` V2.0.1) + gw_thermal_rls.c (`Diff-RLS` V2.0.1)
    └─ gw_flash_spooler.c (Urgent/History 双队列 + 强制 Cloud ACK 两阶段提交)
    │ USB-TTL -> /dev/ttyUSB1 (115200 8N1, 矿安综59号 JSON)
    ▼
[E840-TTL 4G 模组 (独立 5V/2A+ 供电 + SIM卡, MQTT 透传)]
    ┆   <<< 真实 4G 蜂窝公网 >>>
    ▼
[MQTT Broker: broker.emqx.io:1883]
    ├─ 上行 Topic: mineshield/dev_cdut_xfgw08_9c4e/uplink
    └─ 下行 ACK : mineshield/dev_cdut_xfgw08_9c4e/downlink/ack
    ▼
[Windows PC: run_mineshield.py (开启 MQTT) -> http://127.0.0.1:8080 四页控制台实时联动 + 回发 cloud_ack]
```

---

## 一、接线前三条硬件铁律（防烧模组与排针）

1. **先拧天线再上电**：`E22-400T22U` 与 `E22-400T22D` 上电发包前**必须拧紧 `470–510 MHz` 胶棒天线**，`E840-TTL` 必须接好 4G 天线与有效流量 SIM 卡（空载发射易损坏功放 PA）。
2. **`E840-TTL` 严禁从 USB-TTL 或 Nano 排针取电**：4G 驻网/发射瞬间峰值电流达 `1.5–2.0 A`，请务必使用**独立 `5 V / 2 A+` 电源**给 `E840-TTL` 供电，并将独立电源 `GND` 与 USB-TTL `GND` **共地**；USB-TTL 仅连 `TXD ↔ RXD`、`RXD ↔ TXD`、`GND ↔ GND`。
3. **优先走 Nano USB 口（USB-TTL）**：`Jetson Nano` 的 J41 40-pin 排针经过 `TXB0108` 弱驱动电平转换芯片，极易丢包；建议 `E22-400T22D` 和 `E840-TTL` 均通过 3.3V USB-TTL 插在 Nano USB 口上（识别为 `/dev/ttyUSB0`、`/dev/ttyUSB1`），并确保当前 Linux 用户已加入 `dialout` 组（`sudo usermod -aG dialout $USER` 重登生效）。

---

## 二、两款模组一次配置清单（严格遵守工信部 52 号文）

### 1. `E22-400T22U` 与 `E22-400T22D`（两端参数必须完全一致）
使用亿佰特官方上位机 `RF_Setting`（将模组跳线置配置模式 `M1=1, M0=0`；配置完改回透传模式 **`M1=0, M0=0`**）：
- **工作频点（信道）**：`CH = 76 (0x4C)` → **$410.125 + 76 = 486.125\text{ MHz}$**（合法落入 `470–510 MHz` 且在模组 `410.125–493.125 MHz` 硬件频段内）；
- **发射功率**：`17 dBm`（寄存器档位 `01` = **`50 mW`**，严禁选默认的 `22 dBm`）；
- **串口参数**：`9600 bps, 8N1`；**空中速率**：`2.4 kbps`；**传输模式**：透明传输（Mode 0）。

### 2. `E840-TTL` 4G DTU（MQTT 透传配置）
使用 USB-TTL 接电脑串口助手（`115200 8N1`），发送 `+++`（不带回车）收到 `+OK` 后 3 秒内发 `AT` 进入配置模式，通过亿佰特 `E840` 上位机或 AT 指令写入与 [mqtt_config.json](file:///e:/mining/gateway-59/mqtt_config.json) 严格一致的主题：
- **工作模式**：标准 MQTT 3.1.1 透传模式
- **Broker 地址与端口**：`broker.emqx.io` / `1883`（无用户名密码，TLS 关）
- **发布主题（Publish）**：`mineshield/dev_cdut_xfgw08_9c4e/uplink`（QoS 1）
- **订阅主题（Subscribe）**：`mineshield/dev_cdut_xfgw08_9c4e/downlink/ack`（QoS 1）
- **串口参数**：`115200 bps, 8N1`，保存并重启（`AT+REBT`）。

---

## 三、Jetson Nano 端一键拉取、原生编译与自检

在 Jetson Nano 终端执行：

```bash
cd ~/mining            # 或您 clone 仓库的目录
git pull origin main
cd firmware/hil_jetson
chmod +x build_and_test_nano.sh
./build_and_test_nano.sh
```

正常应看到 **6/6 纯 C99 实机自检全部 `[PASS]`**，并打印 Cortex-A57 实测 256 点 Hann RFFT 耗时（`µs/frame`）、离线声光触发延迟（`µs`）与峰值内存（`Peak RSS KB`）。

---

## 四、全闭环实机无线 + 4G 联调四步验收

### 第 1 步：Windows PC 启动 MineShield 云端控制台（开启真 MQTT 联调）
不要设 `MINESHIELD_DISABLE_MQTT=1`，在 PowerShell 直接运行：
```powershell
e:\mining\.venv\Scripts\python.exe e:\mining\run_mineshield.py
```
浏览器打开 `http://127.0.0.1:8080`，确认右上角/设备页 MQTT 状态显示已连接 `broker.emqx.io:1883`。

### 第 2 步：Jetson Nano 启动双串口纯 C99 网关守护程序
确认 `ls -l /dev/ttyUSB*` 对应的口号后运行（假设 `ttyUSB0` 接 `E22-400T22D`，`ttyUSB1` 接 `E840-TTL`）：
```bash
./xf_gw08_hil_daemon --lora-dev /dev/ttyUSB0 --lora-baud 9600 --cell-dev /dev/ttyUSB1 --cell-baud 115200
```
> 若暂未插 SIM 卡想先单独验证真 LoRa 无线空口收发，可省略 `--cell-dev` 并加 `--mock-ack`。

### 第 3 步：Windows PC 插上 `E22-400T22U` 启动真射频多节点发包器
在设备管理器查看 `E22-400T22U` 的 COM 口号（例如 `COM5`），运行交互菜单：
```powershell
e:\mining\.venv\Scripts\python.exe e:\mining\firmware\hil_jetson\pc_node_lora_tx.py --port COM5 --baud 9600 --scenario interactive
```

### 第 4 步：现场四项必验闭环
1. **选 `[2]`（4 节点同步露天爆破）**：观察 Nano 终端依次收到 4 帧并打印 `CONFIRMED_MINE_BLAST`，**零本地号角触发**，Windows 控制台零红/橙误报；
2. **选 `[3]`（盘江恒普 `987 mm/d` 红警）**：观察 Nano 终端红底告警秒弹 `[LOCAL 120dB SIREN FIRED]`，`/tmp/mineshield_siren_state.json` 置位 `true`，约 1–2 秒后 Windows 四页控制台 `L1LF04` 实时翻红，且 Nano 终端打印 `[4G ACK] msg_id=... committed=1`；
3. **物理断 4G 供电黑盒实测**：**直接拔掉 `E840-TTL` 独立 5V 电源** → Windows 选 `[1]` 发 3 帧心跳 → 再选 `[4]` 发临滑断线红警 → 确认 Nano **断网状态下 `<5 ms` 立刻拉响本地声光**、Urgent 队列每 8 秒重发但不删包（`retries` 递增）→ **重新插回 `E840-TTL` 5V 供电** → 确认 4G 恢复后红警插队第 1 位先到 Windows 控制台，收到真 `cloud_ack` 后才清理缓存并按时间顺序补齐 3 帧历史心跳！
4. **选 `[5]`（喀斯特硬岩 `0.1 Hz` 主频降 + 微破裂群）**：确认 Nano 精准解出 `f0=3.2Hz`，Windows 控制台 `L1LF02` 触发 C2 告警并回传 `cloud_ack`。
