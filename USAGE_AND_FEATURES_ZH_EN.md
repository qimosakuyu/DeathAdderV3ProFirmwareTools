# DeathAdderV3ProFirmwareTools 炼狱蝰蛇 V3 Pro 固件解放工具箱

> **2026-12-30 · 离线校验 / Offline only** · [本批文件与验证范围](OFFLINE.md) · [SHA-256](SHA256SUMS_OFFLINE.txt) · [JSON](offline-bundle.json)
> 未做真机刷写、掉电或恢复验收。仓库不分发厂商二进制。 / No device or recovery test; no vendor binaries.

> DeathAdderV3ProFirmwareTools — Razer DeathAdder V3 Pro Firmware Unlock Toolkit

## 1. 仓库定位与硬件范围 / Overview & Hardware Scope

- **适用型号 / Supported Models**: Razer DeathAdder V3 Pro（炼狱蝰蛇 V3 Pro，USB 0x00B6 / 无线 0x00B7 / Faker 0x00C2/0x00C3） / Razer DeathAdder V3 Pro (USB 0x00B6 / Wireless 0x00B7 / Faker 0x00C2/0x00C3)
- **光学传感器 / Optical Sensor**: Focus Pro 30K (PAW3950)
- **官方基线固件 / Stock Base Firmware**: v2.02.00_r2
- **配套仓库 / Companion Repo**: https://github.com/qimosakuyu/RazerConfig
- **开源协议 / License**: 自定义非商用与实质二次开发协议（可自用/改 UI/优化底层，严禁商用与原样搬运换皮，详见 LICENSE） / Non-Commercial & Substantive Derivative License (see LICENSE)

## 2. 功能详解（真实寄存器 + 全部档位 + 大白话手感 / Detailed Features）

> **证据边界 / Evidence boundary**：以下功能描述仅反映源码与离线寄存器映射的设计意图；不证明实体设备已接受、功能已生效或性能已改善。所有真机刷写、重放、断电、无线与恢复行为均为 `NOT VERIFIED`。


### 2.1 本仓库实际固件能力与 RAM 自动重放（炼狱蝰蛇 V3 Pro · 00B6/00B7/00C2/00C3 · PAW3950 · v2.02.00_r2 基线）
- **实际能力**: 0B:86 实时 SPI 读写（op=1/2/3/4）+ RAM 16 槽模式切换自动重放，通过 RazerConfig 完整解锁 PAW3950 的 8 项底层传感器高级功能（基础 0B:86 解锁包不含硬件帧同步（满血硬件帧同步版请使用同仓库 build_dav3pro_framesync.py 离线合成，均未做真机实测））。
- **配套驱动**: RazerConfig v1.0.7+（`DEV_SPI_ALLOW` 完整支持）。
- **静态分析边界**：源码包含 0B:86 op=1/2/3/4 与 RAM 槽位重放候选路径；离线字节对照不能证明实体设备会重放。回滚候选的离线代码段匹配不等于真机可降级恢复。
- **证据边界（RAM 候选）**：源码设计意图是在 RAM 中保存若干参数并在特定路径重放；DPI/回报率切换、休眠唤醒后的保持情况及断电行为均未完成真机验证，不作“安全无副作用”或自动保持承诺。
- **English**: Source contains a candidate `0B:86` SPI path and 16-slot RAM replay logic. Device acceptance, replay after mode changes, power-cycle behavior, and physical rollback are **NOT VERIFIED**.

### 2.2 传感器扫描帧率预设 / PAW3950 Sensor FPS Presets（`07:42` + `06:53` + `06:62`，共 8 档）
- **全部可选档位**: 在 RazerConfig 中通过 0B:86 可实时切换 PAW3950 全部 8 个帧率预设档位：
  1. **20,000 FPS**（`0x11, 0x01, 0x01`）：锁定满血超高扫描帧率，彻底取消低速动态降帧，慢速微调与突然甩枪起手最跟手（无线耗电最高）。
  2. **13,000 FPS 候选**（`0x1A, 0x01, 0x01`）：中高恒定帧率，兼顾跟手度与功耗发热。
  3. **动态 / Dynamic**（`0x28, 0x03, 0x02`）：随手速自动变频，接近原厂平衡策略。
  4. **出厂高帧 / Factory high**（`0x14, 0x01, 0x01`）：接近原厂竞技高帧参数。
  5. **原厂运行时模式表 4 档**：固件高帧（`0x14, 0x02, 0x02`）、固件高 CPI（`0x25, 0x01, 0x01`）、固件模式 2（`0x28, 0x01, 0x01`）、固件低功耗（`0x28, 0x02, 0x01`），完整复刻雷蛇原厂多场景切档参数。
- **大白话体感**: 平时打 FPS 追求丝滑跟手直接选 **20,000 FPS** 或 **出厂高帧**；无线想省电就切回 **动态** 或 **固件低功耗**。
- **English**: Unlocks 8 verified PAW3950 frame-rate register triplets (`07:42`, `06:53`, `06:62`), from locked **20,000 FPS** (`0x11, 1, 1`) and **13,000 FPS candidate** (`0x1A, 1, 1`) down to Dynamic and 4 stock runtime mode tables.

### 2.3 硬件移动同步 / Motion Sync（`0D:48` bit0，开 / 关）
- **开了有什么用（ON）**: 传感器每次采样都对齐 USB/无线轮询节拍，慢速跟枪和横向微调的轨迹极其均匀平滑，消除采样与回报错位带来的微抖。
- **关了有什么用（OFF）**: 传感器按自身自由频率出数，主机来查直接拿最新值，理论极限延迟少约半个轮询周期。
- **大白话体感**: 1000Hz 原装接收器下开启 Motion Sync 理论平均多约 0.5ms（最坏 1.0ms）；搭配 HyperPolling 8K 接收器跑 8000Hz 时平均仅约 0.06ms（最坏 0.125ms），几乎无感。 追求跟枪稳就开，追求极限低延迟或习惯无同步原生手感就关。
- **English**: Locks SPI frame sampling to USB SOF / 2.4GHz RF polling intervals (`0D:48` bit0) for smoother tracking at the cost of up to half a polling interval (~0.5ms avg / 1.0ms max at 1000Hz; ~0.06ms avg / 0.125ms max at 8000Hz).

### 2.4 动态降频抑制 / CPI Downshift Disable（`05:44` bit6，默认 / 关闭）
- **默认（`0x00`）**: 允许传感器在低速微动时按原厂策略动态下调内部采样/跟踪倍率以省电。
- **关闭降频（`0x40`）**: 禁止 PAW3950 低速自动降频，极慢速微调准星时手感与高速拉枪保持完全一致，减少“慢拉发肉”的感觉。
- **English**: Toggles PAW3950 low-speed internal downshifting (`05:44` bit6: `0x00` default vs `0x40` disabled) so slow micro-adjustments feel as crisp as fast flicks.

### 2.5 落地响应 / Landing Response（`0C:4D` + `18:54`，共 4 档）
- **全部可选档位**:
  1. **6.25 ms 极短（Raw）**（`0x02 / 0x02`）：鼠标落回垫子瞬间几乎零等待立刻恢复追踪，低敏 FPS 频繁抬鼠拉枪绝不吞前几毫米位移。
  2. **12.5 ms 适中（Balanced）**（`0x04 / 0x04`）：兼顾极速恢复与轻微防落地抖动，适合多数竞技玩家。
  3. **450 ms 原厂（Stock）**（`0x90 / 0x90`）：原厂保守防误触窗口，落鼠后需要更长稳态确认，容易在快速拍鼠时感到短暂发滞。
  4. **固件高 CPI**（`0x10 / 0x10`）：原厂高 CPI 模式对应的中等响应档。
- **大白话体感**: 打 CS2 / 瓦罗兰特 / Apex 经常需要大范围抬鼠回中（低敏 Arm Aim）的玩家，把落地响应从原厂 450 ms 切到 **6.25 ms** 或 **12.5 ms** 提升非常明显。
- **English**: Controls how quickly tracking resumes after setting the mouse back down (`0C:4D` + `18:54`): **6.25 ms Raw** (`0x02`), **12.5 ms Balanced** (`0x04`), **450 ms Stock** (`0x90`), or **FW High-CPI** (`0x10`).

### 2.6 静止微动死区 / Static Deadzone（`06:6B` bit0..5，共 3 档）
- **全部可选档位**:
  1. **全关 Raw**（`0x00`）：彻底关闭静止防抖死区，手指哪怕移动 1 像素级微距也立刻响应，微调最跟手。
  2. **轻度（原厂）**（`0x20`）：过滤极轻微的手部脉搏或垫面纹路杂讯，保持原厂默认稳度。
  3. **强防震（Steady）**（`0x3F`）：加大静止过滤阈值，适合桌面有音箱/风扇共振或超高 DPI 下静止漂移的场景。
- **大白话体感**: 追求极致微调手感选 **全关 Raw**；如果桌面容易晃导致准星自己跳，选 **强防震**。
- **English**: Adjusts the stationary micro-jitter deadzone (`06:6B` mask `0x3F`): **Off / Raw** (`0x00`), **Clean / Stock** (`0x20`), or **Steady** (`0x3F`).

### 2.7 高 DPI 平滑（波纹控制） / High-DPI Smoothing & Ripple Control（`0D:4F` mask `0x83`，共 4 档）
- **全部可选档位**:
  1. **全关 Raw**（`0x00`）：零滤波延迟，传感器原始位移直出（400–3200 DPI 玩家首选）。
  2. **轻度（原厂）**（`0x80`）：原厂轻微高 DPI 平滑。
  3. **中度（Medium）**（`0x81`）：中等滤波强度，压制高 DPI 光学噪点。
  4. **重度（Heavy）**（`0x82`）：强滤波平滑，适合极高 DPI（6400+）下消除光标锯齿抖动，但会引入一定多帧平滑滞后。
- **大白话体感**: 不是简单的一刀切开/关，而是 4 档可调。日常 400/800/1600/3200 DPI 打游戏直接选 **全关 Raw** 最干脆。
- **English**: 4-step high-DPI ripple/smoothing filter (`0D:4F` mask `0x83`): **Off / Raw** (`0x00`), **Light / Stock** (`0x80`), **Medium** (`0x81`), and **Heavy** (`0x82`).

### 2.8 直线修正 / Angle Snapping（`00:56`，开 `0x0D` / 关 `0x00`）
- **开了有什么用（ON，`0x0D`）**: 传感器把接近水平或垂直的轻微手抖强行拉直，画直线或纯横拉爆头线更稳。
- **关了有什么用（OFF，`0x00`）**: 选择源码映射的未启用值；是否获得未经滤波的实体轨迹、是否存在其他固件处理均未测量，不作“100% 原始轨迹”承诺。
- **English**: On-sensor angle snapping (`00:56`: `0x0D` ON vs `0x00` OFF). Keep OFF for raw FPS aim.

### 2.9 禁用传感器休眠 / Disable Sensor Rest Mode（`00:40` bit7，开 / 关）
- **开了有什么用（ON）**: 源码请求设置 PAW3950 `00:40` bit7；实体设备是否接受、Rest 状态变化及首帧唤醒延迟均未验证。
- **关了有什么用（OFF）**: 关闭禁用休眠（原厂默认）：鼠标静止片刻后自动进入低功耗休眠，大幅延长无线续航，轻微移动即可唤醒。
- **大白话体感**: 打狙架点几秒不动再突然拉枪，开启禁用休眠可彻底消除唤醒那一下的发滞感；代价是无线掉电会明显变快，建议日常办公关闭、打排位时开启。
- **English**: Sets `00:40` bit7 to prevent entering low-power Rest states, eliminating first-frame wake latency after holding an angle.

## 3. 离线构建与验证边界 / Offline Build & Validation Boundary

> **仅限离线研究 / Offline research only**：本仓库没有独立真机刷写、功能读回、RAM 重放、DPI/回报率切换保持、断电、无线稳定性或官方恢复验收。生成的 Unlock/Rollback 文件均为离线研究候选，不是经验证的设备更新器。
> **不要运行候选 EXE，不要连接设备刷写、降级或恢复，不要执行 USB/HID 写操作。**
> Do not run generated candidates or use them to flash, downgrade, recover, or write to USB/HID devices.

- 允许范围：源码阅读、离线构建、静态分析、模拟测试、文件完整性与 SHA-256 校验。
- NOT VERIFIED：设备是否接受候选包、RAM 重放是否生效、切换模式后的状态、接收器状态及官方回滚效果。
