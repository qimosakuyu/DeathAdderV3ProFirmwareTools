# 炼狱蝰蛇 V3 Pro (00B7/00B6) 离线固件解放工具（v2.02.00_r2）

本仓库为 炼狱蝰蛇 V3 Pro (00B7/00B6) 的离线 0B:86 持久化 SPI 钩子固件源码、Unicorn ARM Cortex-M4 仿真测试与离线打包脚本。

## 核心架构
- 传感器：Focus Pro 30K (PAW3950)
- 0B:86 钩子：0x20012168 (424/546 B)
- 模式切换回放：0x20012464 (214/536 B)
- 持久化 SRAM：0x2003F000 (D3P2)（16 槽位，支持 op=1 写入/op=2 读取/op=3 清空/op=4 查询）
- 兼容性提示：RazerConfig v1.0.7 已原生开启 DEV_SPI_ALLOW，刷完即用。

## 成品与校验
- 解放包：DeathAdderV3Pro_00B700B6_Unlock_v2.99.00.exe（门禁版本 2.99.00，SHA-256：88c6b8a7d66841e7e9fc3392c2ab08ead18a8a1724505af65675bcd5d725249c）
- 回滚包：DeathAdderV3Pro_00B700B6_Rollback_v2.02.00.exe（门禁版本 9.99.99，Dev1/Dev2 100% 原厂，SHA-256：e58504df3c3dc7caa571e4441a5c7e1451d16cc2c8ee77c0746bebb4bd971f7c）

## 状态声明
- 离线 Unicorn 11/11 仿真通过、SFX 回读通过（physical_confirmation: false，尚未实机刷写验证）。
