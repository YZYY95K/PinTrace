# 在本机重建 PinTrace 演示原理图

使用 Windows 上嘉立创 EDA 专业版的公开 CLI 与 `eda` API。生成器只负责制作演示资料，和读取用户工程的 PinTrace 导出器分开。实测客户端版本为 4.1.128.eafc08c8。

在仓库根目录运行以下命令。

```powershell
python -B -X utf8 tools/fixtures/build.py
```

- 初建时需要半离线模式和可用的标准器件库。脚本不会切换模式。检索只使用标准型号和立创编号。新工程名由脚本生成，存入客户端当前本地工程库。脚本不改动原有工程。
- 默认程序为 `%LOCALAPPDATA%\Programs\lceda-pro\lceda-pro.exe`，默认本地工程库为用户文档下的 `LCEDA-Pro\projects`。实际位置不同可指定 `--cli` 和 `--projects`。后者用于查找新生成的工程，不会改变客户端的存储设置。
- 每次运行新建 `.work/fixture-lab/run-…`。若模板已保存，复制后的重开检查中断，可传 `--resume` 加终端显示的 `run-…` 目录名。重开检查只处理完整副本。
- `projects/B11/` 中保留与入口同名的整个工程目录。`before/` 和 `raw/` 分别记录首次保存和独立副本重开的 .enet、区域 PNG、DRC 结果和坐标。副本的顶层 `projectId` 可能改变，校验其余全部 JSON 字段。原始记录与工程只在本机保留。
- 无界面会话按打开时返回的标识单独关闭。遇到就绪超时、意外工程结构、引脚位置异常、DRC 警告或回读不符时停止。脚本未设计 PCB，也没有下单或发布步骤。
