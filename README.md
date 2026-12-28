# PinTrace　电路改版回归定位与最小失效改动分析工具

#嘉立创EDA AI生态热身赛

**两版原理图都通过了严格 DRC，J1 的 1 脚还能连到 J2 的 1 脚吗？** 在[第 5 版](examples/schematics/A05.png)，这条路径经过 JP1。在[第 6 版](examples/schematics/A06.png)，两侧仍各有下拉电阻，唯一允许跨接的跳线却已被移除。PinTrace 找到第一次确认断开的相邻版本，并给出每一步经过的引脚。

适合原理图改版验收、自动化改板后的回归检查，以及量产前的选配核对。输入是一批按顺序保存的嘉立创 EDA 专业版工程或网表、一对引脚和一份明确的桥接清单。每次运行生成离线 HTML 与 JSON。

![双跳线演示原理图，主路从 J1 经 JP1 或 JP2 至 J2，辅助支路位于下方](examples/schematics/B11.png)

## 三分钟复现

在本仓库根目录执行以下命令。Python 3.10 及以上即可，无需安装第三方运行库。示例直接读取已去除工程标识的 `.enet`，无需启动 EDA 或登录。

```powershell
python -B -X utf8 tools/demo.py
python -B -X utf8 tools/accept.py
```

打开 `pintrace-out/demo/index.html`。保持上方 JP1 关闭，保留 R4，打开下方 JP2，确认两端从断开变为连通。关闭“JP2 允许跨接 1、2 脚”，同一张图会重新显示断开。图册只切换已核验的组合。点击报告可定位到当前版本，JSON 保存该组的完整时间线。也可以直接运行任一案例。

| 命令 | 可核对的预期 |
| --- | --- |
| `python -m pintrace examples/A.json -o out/A` | A05 仍可经 JP1 到达，A06 第一次确认断开。前面的移动、改名和移除 R4 不会导致断开。 |
| `python -m pintrace examples/B.json -o out/B` | 保留 JP1 或 JP2 任一只都能连接。B00 断开，重放需同时移除两只跳线。 |
| `python -m pintrace examples/B-one.json -o out/B-one` | 工程完全相同，只许可 JP1。第一次确认断开提前到 B01。 |
| `python -m pintrace examples/C.json -o out/C` | C02 断开，C04 恢复。C05 缺网表，C06 观察到断开，C07 再次恢复。 |
| `python -m pintrace examples/D.json -o out/D` | D03 首次观察到断开。因 D02 未知，直到 D04 → D05 才能相邻确认一次断开。 |

两只跳线都拆下时，保留 R4 会打开独立的双删对照。可选择[许可两只](examples/B-control.json)或[只许可 JP1](examples/B-one-control.json)。两份清单都从 B11 到 B00_control，末版有 7 个器件。关闭 R4 则回到原四版序列，B00 有 6 个器件。

每个输出目录有 `report.html` 与 `report.json`。运行时可用 `--gate` 接入持续集成。默认退出码 0 表示报告生成完成，即使报告中有断开或未知。使用 `--gate` 后，0 为全部通过，3 为有断开，4 为有未知或所请求的组合反证未完成，4 的优先级高于 3。清单或输出错误返回 2。示例 B 中有预期内的断开，启用此选项会返回 3。

## 接入自己的工程

1. 每个版本保存到独立的完整本地目录，停止编辑。不要单独复制 `.eprj3` 入口。
2. 按[清单格式](docs/contract.md)写出端点、桥接许可和按时间排列的快照。网表填 `enet`，专业版工程填 `project`。建议先用已知正常和已知断开的两版校对许可。
3. 如有工程输入，按[客户端核对步骤](docs/cli-export.md)准备专业版和 CLI。只读网表模式无需指定客户端。

```powershell
$client = Join-Path $env:LOCALAPPDATA 'Programs\lceda-pro\lceda-pro.exe'
python -B -X utf8 -m pintrace my/check.json --eda $client -o my/reports --cache my/export-cache
```

以上示例假定工程位于 `my/snapshots/版本编号/` 下。可选 `--no-cache`、`--timeout 90`、`--trials 512`、`--quiet`。同一输出目录再次运行会更新两个同名报告。保留旧记录时请另选目录。

工具在独立的工程副本中调用专业版原理图网表导出接口，逐次核对源目录内容。相同输入、导出器版本、工具版本、规则和映射可复用已校验的网表。0.1.0 实测八个完整工程首次导出 8 次，分析耗时 160.976 秒。同机复查 8 次命中，零次导出，耗时 3.059 秒。实际耗时取决于客户端启动和主机负载，详见[逐项目标验收与记录](docs/acceptance.md)。

## 结论怎样核对

- **原始路径。** 普通电阻、二极管、电容均不会自动短接。许可只覆盖具体位号和指定脚对，可另限料号。报告保留规范位号及需要时的原图位号。
- **回归位置。** 工具按顺序检查所有快照，分别记录首次观察失败、相邻确认断开、确认恢复和未知区间。网名按保留引脚集合对应。移动的说明来自设计记录或图像对照，网表本身不能识别坐标。
- **逐项撤回。** 选定一段从通过到失败的区间。按器件和关联布线分组，在内存中删除无关改动。只有保留组能重现断开，且分别少一组时都能给出通过路径，才标作 `verified`。[算法和边界](docs/replay.md)说明了为何可能有不止一个结果。
- **器件改名复核。** 0.1.2 在跳线位号消失时会检查脚号、唯一标识、料号与型号。若新位号可能只是同一只跳线改名，报告会保留“未知”。缺少料号或型号不会作为断开的证据。旧版遇到这类输入，请按[复核步骤](docs/scope.md)重新分析。
- **不确定性。** 缺件、空网、重号、位号映射不清或未完成的导出都可能让判断失去依据。保守策略会给出具体诊断。缺失的被测端点不能当成断开。连通复核不能预测电压、电流、阻抗、装配或实物可靠性。

## 资料与复测

- [工程生成和重开校验](tools/fixtures/README.md)　[输入与缓存](docs/inputs.md)　[网表子集](docs/enet.md)　[机器报告字段](docs/contract.md)
- [验收表](docs/acceptance.md)　[脱敏实测记录](docs/observations.json)　[技术范围、外部依赖与 AI 辅助](docs/scope.md)
- `python -B -X utf8 -m unittest discover -s tests -t .` 运行核心测试。另用 `python -B -X utf8 -m unittest tools.fixtures.test_recordings` 检查演示资料清洗。更深入的组合与界面复验见验收表。

开发、文档、示例生成与测试有 AI 辅助。运行时不依赖模型。原始工程、缓存和报告可能含内部设计信息，请仅保存在可信的本机目录。
