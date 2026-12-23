# DeathAdderV3ProFirmwareTools

> **下载前必看 / Before Downloading**：本仓库遵守零厂商专有分发原则，**Releases 中只放 SHA-256 校验文件，不提供现成 EXE**。请先从[雷蛇官方支持页](https://mysupport.razer.com)下载对应型号的原版升级器，再按下方命令在自己电脑上离线合成解锁包与回滚包。

**DeathAdderV3ProFirmwareTools 炼狱蝰蛇 V3 Pro 固件解放工具箱**  
**DeathAdderV3ProFirmwareTools — Razer DeathAdder V3 Pro Firmware Unlock Toolkit**

> **完整中英使用说明与功能详解（含开/关对比 + 专业术语 + 大白话）**: 请阅读 [USAGE_AND_FEATURES_ZH_EN.md](./USAGE_AND_FEATURES_ZH_EN.md)  
> **Full Bilingual Usage & Feature Guide (ON/OFF + Technical + Plain Language)**: See [USAGE_AND_FEATURES_ZH_EN.md](./USAGE_AND_FEATURES_ZH_EN.md)

## 硬件与固件信息 / Hardware & Firmware Info

- **Model / 型号**: Razer DeathAdder V3 Pro（炼狱蝰蛇 V3 Pro，USB `0x00B6` / 无线 `0x00B7`，兼容变体 / HyperPolling 8K 接收器 `0x00C2` / `0x00C3`）
- **Sensor / 传感器**: Focus Pro 30K (PAW3950)
- **Stock Base / 官方基线**: v2.02.00_r2
- **Companion Driver / 配套驱动**: https://github.com/qimosakuyu/RazerConfig
- **License / 协议**: 自定义非商用与实质二次开发协议（可自用、可改 UI/优化底层，严禁商用与原样搬运换皮，详见 [LICENSE](./LICENSE)）

## 核心解锁功能速览 / Key Features at a Glance

- **0B:86 实时 SPI 通道 + RAM 16 槽重放 / 0B:86 Livehook + 16-Slot RAM Replay**: 在原厂固件挂载安全 SPI 读写钩子，搭配 RazerConfig v1.0.7+ 解锁 PAW3950 全部 8 项底层传感器高级控制；切换 DPI/回报率自动重放不掉配置。
- **鼠标端硬件闭环帧同步引擎 / Mouse-Side Closed-Loop Frame Sync Engine（`framesync_dav3pro.c`）**: **注意：本工具只修改鼠标端固件（Dev2），未改动接收器（Dongle / Dev1）固件**，并非接收器发硬触发的双端硬件同步，而是鼠标端单端闭环锁相——利用 nRF52840 硬件 `GPIOTE (P1.00) + PPI CH8 + TIMER4 CC1/CC2` 捕获 PAW3950 `MOTION` 帧沿，以接收器已建立的 2.4G 无线固定时隙为基准微调 `07:42` 帧周期（100% 无损压缩原位腾出 4.25 KB，镜像总长 85,712 B 不变；含 1K/2K/4K + Opt-In 8K 锁相、D=1/D=2 1/4 阻尼、`IDLE_HOLD` 4 边沿滞回、Bank-0 防砖隔离、`07:42` 读前快照 `0x2003FF80` 与完整 `0B:86` 25 字节遥测；冷启动默认关闭）。
- **真实内部版本号同步升级（`v2.02.00` → `v2.99.00`）**：同步修改内部 `00:81` / `00:87` 版本号（`0x20024226`），刷完重启后升级器直接识别完成不再提示继续更新，也不会与原厂版本混淆；回滚用 `Rollback` 包（`9.99.99` 门槛）恢复原厂。
- **可选 `--txpower8` 满血 `+8 dBm` 2.4G 射频解锁**：原厂将 `RADIO->TXPOWER`（`0x4000150C`）锁在 `+4 dBm`（`0x20017AB8` / `0x20022C90`），构建时加 `--txpower8` 解锁至 nRF52840 上限 `+8 dBm`（发射功率 2.5 倍，高干扰 4K/8K 抗丢包更稳；默认保持 `+4 dBm` 省电）。Unicorn 仿真 **23/23 PASS**（实机刷写未验证）。
- **传感器扫描帧率 8 档预设 / 8 Sensor FPS Presets（`07:42 / 06:53 / 06:62`）**: 可选 20,000 FPS、13,000 FPS 候选、动态、出厂高帧及 4 个原厂运行时模式表，按需在极速跟手与无线续航间切换。
- **落地响应 4 档 / Landing Response（`0C:4D + 18:54`）**: 可选 6.25 ms 极短、12.5 ms 适中、450 ms 原厂、固件高 CPI（0x10），低敏频繁抬鼠落回垫子秒跟手。
- **静止微动死区 3 档 / Static Deadzone（`06:6B`）**: 可选全关 Raw（0x00）、轻度原厂（0x20）、强防震（0x3F）。
- **高 DPI 平滑（波纹控制）4 档 / High-DPI Smoothing（`0D:4F`）**: 可选全关 Raw（0x00）、轻度原厂（0x80）、中度（0x81）、重度（0x82），中低 DPI 建议全关。
- **动态降频抑制 / CPI Downshift Disable（`05:44` bit6）**: 禁止低速移动时自动降频，慢速微调与高速甩枪手感一致。
- **硬件移动同步 / Motion Sync（`0D:48` bit0）**、**直线修正 / Angle Snapping（`00:56`）**、**禁用传感器休眠 / Disable Rest（`00:40` bit7）**: 全部支持实时开关（1000Hz 下开 Motion Sync 平均多约 0.5ms（最坏 1.0ms），配 8K 接收器跑 8000Hz 平均仅约 0.06ms（最坏 0.125ms））。

详细寄存器实值、全部档位对比、大白话手感说明及中英刷写/回滚步骤，请直接查看 [USAGE_AND_FEATURES_ZH_EN.md](./USAGE_AND_FEATURES_ZH_EN.md)。

## 离线复现与校验（3 步本地合成） / 3-Step Offline Build

- **前置环境**：Windows + Python 3.10+。
- **步骤 1（自备官方原版）**：前往[雷蛇官方支持页](https://mysupport.razer.com)搜索并下载 `DeathAdder V3 Pro` 官方原版升级器 `v2.02.00_r2`。
- **步骤 2（本地合成解锁包与回滚包）**：
```powershell
# 满血硬件帧同步版（需 ARM GCC 14.2.1 + unicorn）：
python build_dav3pro_framesync.py --official ".\DeathAdderV3Pro_00B700B6_FirmwareUpdater_v2.02.00_r2.exe" --out-dir ".\out"
python test_dav3pro_framesync.py

# 基础 0B:86 解锁版：
python build_dav3pro_exe_offline.py --official ".\DeathAdderV3Pro_00B700B6_FirmwareUpdater_v2.02.00_r2.exe" --out-dir ".\out"
python test_dav3pro_dispatch.py
```
- **步骤 3（核对 SHA-256）**：
```powershell
Get-FileHash ".\out\*.exe" -Algorithm SHA256
```

## 刷完怎么用 & 新手避坑 / Quick FAQ After Flashing

1. **怎么确认刷成功了？** 打开配套驱动（[RazerConfig](https://github.com/qimosakuyu/RazerConfig)；毒蝰 V4 Pro 用 [ViperV4ProConfig](https://github.com/qimosakuyu/ViperV4ProConfig)）点击**刷新**，原本灰色的「高级传感器」底层选项亮起并可正常读回，即表示固件钩子已生效。
2. **刷完还能开雷云（Razer Synapse）吗？** 刷机过程与用开源驱动调参时**必须完全退出雷云**，避免雷云后台抢占 HID 接口或把刚写好的寄存器覆盖回原厂值。
3. **风险底线**：离线仿真与字节校验通过**不等于真机实测通过**，请务必同时生成并保留官方回滚包，切勿拿唯一主力鼠标盲刷未经真机验证的实验固件。
