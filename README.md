# DeathAdderV3ProFirmwareTools

> [!WARNING]
> **使用前必读 · 非官方 · 本批仅离线验证**　实验性固件研究工具，不是官方更新器。错刷可能造成鼠标或接收器永久失效，回滚不保证成功。普通调参无需刷固件。
> [完整风险和责任边界 / Read before use](DISCLAIMER.md) · [许可 / License](LICENSE) · [反馈 / Issues](https://github.com/qimosakuyu/DeathAdderV3ProFirmwareTools/issues)
> Experimental firmware tools. The mouse or receiver can become permanently unusable. Recovery is not guaranteed. Offline checks only; no hardware validation.

> **2026-12-30 · 离线校验 / Offline only** · [本批文件与验证范围](OFFLINE.md) · [SHA-256](SHA256SUMS_OFFLINE.txt) · [JSON](offline-bundle.json)
> 未做真机刷写、掉电或恢复验收。仓库不分发厂商二进制。 / No device or recovery test; no vendor binaries.


> [!CAUTION]
> **刷写安全红线 / Flashing Safety Redline**：刷写前务必关闭 Synapse 与所有鼠标驱动，并用有线直连主板 USB 接口——**严禁点击左侧「接收器 / Dongle」页签更新，仅允许点击右侧「鼠标 / Mouse」页签更新**（本仓库仅修改鼠标本体固件，误刷接收器极易导致无线接收器变砖）。进度到达 100% 后直接关闭更新器即可。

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

## 核心解锁功能速览

- **完整底层传感器调参**：搭配 [RazerConfig](https://github.com/qimosakuyu/RazerConfig) 解锁传感器全部 8 项底层控制，切换 DPI 或回报率自动保持不掉配置。
- **鼠标端闭环帧同步（默认关闭）**：**注意：本工具只修改鼠标端固件，未改动接收器固件**，不是接收器发硬触发的双端硬件同步，而是由鼠标自己把传感器出帧节奏尽量对齐到无线读取之前，减少采样等待抖动；可在驱动里随时开关，关闭时与原厂一致。
- **真实版本号同步更新**：刷完重启后升级器直接识别新版本并完成流程，不再卡在“继续更新”，也不会与原厂混淆；需要还原时可运行生成的回滚包写入离线校验一致的原厂代码段（实机是否允许降级恢复需自行验证）。
- **可选满血无线发射功率（`--txpower8`）**：原厂接收器已是满功率，鼠标端为了省电被压低了一档；使用 `build_dav3pro_framesync.py` 构建时加上 `--txpower8`（基础版 `build_dav3pro_exe_offline.py` 不含该开关） 可将鼠标端也拉满，高干扰 4K/8K 环境下抗丢包更稳（不加参数默认维持原厂省电功率）。离线仿真全部通过，实机刷写未验证。
- **传感器扫描帧率 8 档**：可在 20,000 FPS、13,000 FPS、动态与原厂档位间自由切换。
- **落地响应 4 档**：调节抬鼠放回垫子瞬间的跟手速度，低敏玩家频繁抬鼠落回更干脆。
- **静止死区 3 档**：打 FPS 建议全关，极细微的架枪微调更跟手、不发涩。
- **高 DPI 平滑 4 档**：中低 DPI 建议全关追求原生轨迹，高 DPI 可按需开启轻度或中度。
- **禁用静态自动降频**：禁止慢速微调时自动降频，慢速跟枪与高速甩枪手感一致。
- **移动同步（Motion Sync）、直线修正、禁用传感器休眠**：全部支持实时开关；禁用休眠架枪零唤醒延迟，代价是无线续航缩短。

详细寄存器实值、全部档位对比、大白话手感说明及中英刷写/回滚步骤，请直接查看 [USAGE_AND_FEATURES_ZH_EN.md](./USAGE_AND_FEATURES_ZH_EN.md)。

## 离线复现与校验（3 步本地合成） / 3-Step Offline Build

- **前置环境**：Windows + Python 3.10+ + `unicorn`（`pip install unicorn`）；构建基础 `0B:86` 版及运行 `test_dav3pro_dispatch.py` 需安装 `zig`（加入 `PATH` 或设 `ZIG_EXE`）；构建满血帧同步版需安装 `arm-none-eabi-gcc`（加入 `PATH` 或设 `ARM_GCC_DIR` / `ARM_NONE_EABI_GCC`）。
- **步骤 1（自备官方原版）**：前往[雷蛇官方支持页](https://mysupport.razer.com)搜索并下载 `DeathAdder V3 Pro` 官方原版升级器 `v2.02.00_r2`。
- **步骤 2（本地合成解锁包与回滚包）**：
```powershell
# 满血硬件帧同步版（需 arm-none-eabi-gcc + unicorn）：
python build_dav3pro_framesync.py --official ".\DeathAdderV3Pro_00B700B6_FirmwareUpdater_v2.02.00_r2.exe" --out-dir ".\out"
python test_dav3pro_framesync.py

# 基础 0B:86 解锁版（需 zig + unicorn）：
python build_dav3pro_exe_offline.py --official ".\DeathAdderV3Pro_00B700B6_FirmwareUpdater_v2.02.00_r2.exe" --out-dir ".\out"
python test_dav3pro_dispatch.py --official ".\DeathAdderV3Pro_00B700B6_FirmwareUpdater_v2.02.00_r2.exe"
```
- **步骤 3（核对 SHA-256）**：
```powershell
Get-FileHash ".\out\*.exe" -Algorithm SHA256
```

## 验证状态与使用边界 / Verification Status & Usage Boundary

- **当前状态**：本仓库目前只有离线分析、构建、仿真与文件校验证据；尚未完成对应型号的真机刷写、功能读回、断电保持、唤醒稳定性及官方恢复验收（如适用）。因此，当前不能宣称固件钩子已在实体设备生效，也不能承诺修改包或回滚包可被设备接受。
- **如何判定真机生效**：必须在精确型号、硬件版本、连接方式和固件版本均匹配的实体设备上完成刷写与读回验证，并保存原始日志和设备状态证据。仅凭驱动界面选项亮起、离线仿真或文件哈希一致，均不足以证明固件已生效。
- **雷云（Razer Synapse）兼容性**：当前没有足够的真机证据确认与雷云同时运行或切换时的行为；不要把未经验证的经验描述当作兼容性保证。
- **风险底线**：在真机刷写、异常恢复与官方回退路径完成独立验证前，不建议在唯一主力设备上尝试本仓库的实验候选。离线生成回退候选不等于设备一定接受降级。

<!-- LEGAL-NOTICE:START -->
## 安全红线与免责声明 / Safety Redline & Disclaimer
- **刷前四项自检**：① 核对精确型号与 USB PID（严禁跨型号混刷）；② 校验文件 SHA-256；③ 备好原厂回滚包；④ 知晓刷写可能导致保修失效或设备变砖，风险自担。
- **非官方与零原厂二进制 / Non-Affiliation & No Binaries**：独立社区研究项目，与 Razer Inc. 及 PixArt Imaging 无隶属关系，不含亦不分发任何受版权保护的原厂固件镜像；依据本仓 [LICENSE](LICENSE)（非商用许可）按原样（AS-IS）提供，反作弊与赛事合规由用户自负。
- **免费防骗 / Free & Anti-Scam**：完整源码与脚本均在 GitHub 免费获取，严禁商用与二手平台付费倒卖；作者不提供付费售后，请警惕二次打包篡改。
- **权利人通道与完整条款 / Contact & Full Terms**：权利人如有异议请通过 [GitHub Issues](https://github.com/qimosakuyu/DeathAdderV3ProFirmwareTools/issues) 联系核实处理；完整条款见 [DISCLAIMER.md](https://github.com/qimosakuyu/qimosakuyu/blob/main/DISCLAIMER.md)。
<!-- LEGAL-NOTICE:END -->
