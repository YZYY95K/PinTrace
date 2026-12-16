# 立项目标核对表

这组记录面向原理图评审。每个案例检查 J1.1 和 J2.1。通过表示找到允许的连通路径，失败表示两侧可达集合互不相交，未知表示证据不足。辅助电阻 R4 所在的支路与主路分离。

| 立项约定 | 独立预期 | 工具实测 | 复核材料 |
| --- | --- | --- | --- |
| 逐版检查八个真实工程 | 前五版连通。第六版移除 JP1，后续两版保持断开。 | A05 最后通过，A06 首次确认断开。对 A01 至 A06 缩减后只需移除 JP1。 | [A 清单](../examples/A.json) · [第 5 版图](../examples/schematics/A05.png) · [第 6 版图](../examples/schematics/A06.png) |
| 器件移位、网名变化、无关改动 | 位置变化不影响引脚分区。单独移除 R4 不影响主路。 | A01 与 A02、A07 与 A08 的公开网表分别相同。A03、A05 均识别出改名，A04 只移除 R4。 | [图纸与坐标记录说明](../tools/fixtures/README.md) |
| 两项共同致错且有无关改动 | 仅保留任意一只许可跳线仍可连通。 | B11 → B00 的三组改动中保留移除 JP1、移除 JP2，排除移除 R4。保留组与两次撤回的器件和引脚逐项匹配独立工程。 | [B 清单](../examples/B.json) · [仅保留 JP1](../examples/schematics/B10.png) · [仅保留 JP2](../examples/schematics/B01.png) · [双删并保留 R4](../examples/schematics/B00_control.png) |
| 验证规则确实生效 | 在同一批图纸上只许可 JP1，保留 JP2 不足以通过。 | B01 从通过变成失败，首次确认断开从 B00 提前到 B01。 | [只许可 JP1](../examples/B-one.json) |
| 不把未知当通过，能识别恢复 | 序列含两次恢复和一份故意缺失的网表。 | C01 至 C07 依次为连、断、断、连、未知、断、连。C04 与 C07 确认恢复，C06 不标作相邻断开。 | [C 清单](../examples/C.json) |
| 首次观察和确认转折分开 | 首次失败前有缺失。 | D02 未知，D03 首次观察失败，D04 恢复，D05 首次相邻确认断开。首次发生时间不确定。 | [D 清单](../examples/D.json) |
| 客户端、缓存、回查 | 两批同一输入应给出相同的路径、版本结论和单项反证。 | 冷、热记录和脱敏网表重算一致。八版实测第二次导出 0 次。 | [实测数据](observations.json) · [验收程序](../tools/accept.py) |

## 图纸核对

按原理图上的端点、跳线和电阻标注建立预期。工程生成器逐版保存、关闭、复制完整目录、重开，再比对导出图纸和网表。13 个独立工程共核对 94 件次、188 脚次，各次普通与严格 DRC 都通过。A05 到 A06 发生了功能性连通回归，两版依然都通过 DRC。

| 版本 | SRC 侧网名 | DST 侧网名 | 版间变化 | 图上预期 | 实测 |
| --- | --- | --- | --- | --- | --- |
| A01 | SRC | DST | JP1 跨接两端 | 连通 | 连通 |
| A02 | SRC | DST | JP1 左移 | 连通 | 连通 |
| A03 | SOURCE_A | DST | 起点网络改名 | 连通 | 连通 |
| A04 | SOURCE_A | DST | 移除 R4 | 连通 | 连通 |
| A05 | SOURCE_A | SINK_B | R3 右移并修改终点网名 | 连通 | 连通 |
| A06 | SOURCE_A | SINK_B | 移除 JP1 | 断开 | 断开 |
| A07 | INPUT | SINK_B | 移动 J2 并修改起点网名 | 断开 | 断开 |
| A08 | INPUT | SINK_B | 移动 R1 | 断开 | 断开 |

A05 通过路径是 J1.1 → JP1.1 → JP1.2 → J2.1。A06 在起点侧仍能到达 R1.2，在终点侧仍能到达 R2.2。两个电阻的另一端共地，但它们不在许可内。图纸和验收程序由同一开发过程产生，尚无外部工程师签字或真实用户试用评价。

## 完整工程实测

2026 年 12 月 16 日，Windows 11 x64，嘉立创 EDA 专业版 4.1.128.eafc08c8，半离线模式。工程采集期间分析核心对应本地提交 `38e3a88`。每个阶段各运行一次，表中是分析器用单调时钟记录的实测值。包括准备输入、核对客户端、导出或缓存读取、图计算和重放，不包括写出 HTML、JSON。冷指该批工程没有可用的 PinTrace 网表缓存，不代表操作系统、编辑器均冷启动。

| 批次 | 快照数 | 导出尝试 | 缓存命中 | 耗时（秒） |
| --- | ---: | ---: | ---: | ---: |
| A 首次 | 8 | 8 | 0 | 160.976 |
| A 复查 | 8 | 0 | 8 | 3.059 |
| B 首次 | 4 | 4 | 0 | 89.612 |
| B 复查 | 4 | 0 | 4 | 3.096 |
| B 补充对照 | 2 | 1 | 1 | 21.605 |
| C 复用 A | 7 | 0 | 6 | 3.065 |
| D 复用 A | 5 | 0 | 4 | 2.909 |

B 补充对照复用了 B11。C05 和 D02 在清单中故意指向不存在的文件。B-one 只对公开网表重算，未另作工程冷启动计时。网表自带的字段有筛减，公开演示读取网表时不调用客户端，计时不可与工程模式直接相除。

## 复验命令

在仓库根目录执行。Python 用例不启动实际客户端。需要完整工程时，先根据[生成器说明](../tools/fixtures/README.md)生成本机专属演示工程，再按[完整工程清单](device-runs.md)复测。

```powershell
python -B -X utf8 tools/accept.py --out pintrace-out/checked
$env:PINTRACE_DEEP_TESTS = '1'
python -B -X utf8 -m unittest discover -s tests -t .
python -B -X utf8 -m unittest tools.fixtures.test_recordings
```

独立算法对小图用逐对邻接和传递闭包求解，再枚举未标注脚可能的归属。核对 8,192 个连通判断与 10,000 个版本区间。另有高扇出网络、未知桥接、位号重用、改名、非单调改动、超时与缓存损坏测试。深度核验包含逐条检查所有 `verified` 组合和单项撤回的证据。

下列可选交互检查需要 Node.js 和 jsdom。只使用离线文件，不登录、启动 EDA 或发起网络请求。

```powershell
python -B -X utf8 tools/demo.py
node tools/check_demo.cjs pintrace-out/demo/index.html
node tools/check_report.cjs pintrace-out/demo/A/report.html pintrace-out/demo/B/report.html pintrace-out/demo/B-one/report.html pintrace-out/demo/C/report.html pintrace-out/demo/D/report.html
```

`analysis_sha256` 对选定的状态、引脚、路径、差异、时间线和反证内容计算摘要，字段见验收程序的 `canonical` 函数。它排除运行计时、缓存、原工程指纹等随环境变化的字段。摘要用于复核公开示例与采集记录的一致性，不能代替亲自重开工程。
