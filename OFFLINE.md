# DeathAdderV3Pro · 2026-12-30 离线批次 / Offline inventory

未做真机验证。以下仅核对本批本地文件，不代表所有历史版本或其他构建环境。非官方项目，不提供厂商固件下载。

| 文件 / File | Bytes | SHA-256 | 证据 / Evidence |
|---|---:|---|---|
| `DeathAdderV3Pro_00B700B6_FrameSync_MaxRF8dBm_v2.99.00.exe` | 4755955 | `b9fa88d9afd0905ae72fa63503f0af041ba357049b589186f886fcc6ef7d1d6a` | double-build |
| `DeathAdderV3Pro_00B700B6_FrameSync_v2.99.00.exe` | 4755951 | `85398319c1cb142750538f7fe1b1c8292fed598873c13411d9e2b592e70651d0` | double-build |
| `DeathAdderV3Pro_00B700B6_Rollback_v2.02.00.exe` | 4754379 | `e58504df3c3dc7caa571e4441a5c7e1451d16cc2c8ee77c0746bebb4bd971f7c` | reference-match |

仅校验同名、同批次文件。PowerShell：`Get-FileHash -Algorithm SHA256 -LiteralPath 文件路径`。校验失败请停止使用。

**double-build**：核对原厂输入后，同一台 Windows 主机、两份干净源码、分离的输出与缓存，逐字节一致。不是跨平台或两种编译器复现。 / Two isolated builds on one host, byte-identical.

构建入口：`build_dav3pro_framesync.py`。原厂输入：`DeathAdderV3Pro_00B700B6_FirmwareUpdater_v2.02.00_r2.exe`，SHA-256 `5ed5a01874006c814e74aa4713f3f4b7c71a60a31e0eb856eca89fbc51c0ea14`。

本批双构建项与 12 月 27 日对应文件逐字节一致。旧参考记录保留在 Git 历史中。

**reference-match**：对应仓库既有 SHA-256，未在本轮重新构建。 / Matched the existing reference, not rebuilt in this round.

[本批清单](SHA256SUMS_OFFLINE.txt) · [机器可读记录](offline-bundle.json) · [仓库说明](README.md)
