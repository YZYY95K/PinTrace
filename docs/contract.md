# 数据接口 v1

命令行面向重复检查的原理图工程。输入为 UTF-8 JSON 清单，路径相对清单所在目录解析，不能填网络地址。

```json
{
  "schema": "pintrace/1",
  "title": "并联跳线",
  "source": "J1.1",
  "target": "J2.1",
  "identity": "strict",
  "empty_net": "unknown",
  "bridges": [
    {"ref":"JP1","pins":["1","2"],"part":"C123"},
    {"ref":"JP2","pins":["1","2"],"part":"C123"}
  ],
  "snapshots": [
    {"id":"v1","enet":"v1.enet","note":"两只均在"},
    {"id":"v2","project":"copy/v2.eprj3","note":"移除两只"}
  ],
  "replay": {"from":"v1","to":"v2"}
}
```

示例中的 C123 只是格式占位。每个快照给出 enet 或 project 之一。册内保持编号唯一，按清单顺序而非文件时间核验。note 是用户写入的版本说明，不是从网表推断的布局。可用 aliases 将当前位号映射为规范位号，例如 {"P7":"J1"}，映射须一一对应。编号严格区分 01 与 1。严格模式核对相关器件的身份、料号和引脚定义，若不同独立副本的标识符变化，只有显式选择 reviewed_refs 才按经核对的位号和料号解释。许可中可省略 part，若指定则逐版核对供应商料号。缺失的跳线不产生导通边。empty_net 默认为 unknown，使用 isolated 明确同意将空网络引脚视为独立孤点。故障缩减只在选定两版的图副本上进行。

## 报告

JSON 与 HTML 使用同一份字典。字段名只表示机器接口。缺失的可选字段显示“无”。所有输入文本均应按普通文本渲染。

- 根节点有 schema 值 pintrace-report/1、title、source、target、identity、empty_net、bridges、snapshots、summary、replay、metrics。
- summary 含 first_fail（首次观察失败编号）、first_break（确认相邻通过到失败的首个终点编号）、last_pass（首次失败前最近一次通过）、restored（确认相邻恢复的编号列表）、gaps（数组，每条含 first、last、before、after，边界以 null 表示）。未出现的单值为 null。跨过未知区间不标注确定转折。
- snapshots 每条含 id、note、state、code、reason、event（可读的中文状态说明）、input_type（enet 或 project）、fingerprint（SHA-256，可能为空）、cache（hit、miss、off、none）、elapsed_ms。state 枚举 pass、fail、unknown。stats 含 components、pins、nets、floating、bridges 数量。endpoints 数组每项为 pin、physical、net。path 是有序数组，每条含 from、to、kind（net 或 bridge）、via（网名或位号）。islands 数组给两侧可达证据，每项含 pin、count、pins、nets。无内容使用空数组或空字典。
- 每次相邻版本可比时，change 含 added、removed（位号数组）、renamed（每项有 from、to、count）、rewired（受影响引脚数组）、equivalent（连接分区相同）。不可比为 null。名称变动与布线拓扑变动分开。
- replay 省略请求时为 null，否则含 state（verified、inconclusive 或 unavailable）、from、to、reason、groups、kept、checks、trials、trace、breaks。groups 每项有 id、kind、title、detail、pins。kept 给出保留组的编号列表。checks 先列保留组合再逐项撤回，每项有 omit（撤掉的编号或 null）、state、code、reason、path、islands。trials 是实际计算的不同组合数。trace 为重放记录列表。breaks 为基准通过路径上在失败版本中中断的原始跳步，即 from、to、kind、via。不推断具体物理断线位置。
- metrics 含 snapshots、exports、cache_hits、elapsed_ms、pass、fail、unknown。耗时单位毫秒。exports 是实际尝试调用客户端导出的次数，非项目文件数。

报告不展示个人工程的绝对路径、账号或会话信息。网名、料号和端点本身仍可能是私有设计内容。输出默认本地保存。
