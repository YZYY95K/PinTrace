# 网表读取与边界

参考[嘉立创官方网表规范](https://github.com/easyeda/easyeda-netlist-format)，以 UTF-8 JSON 读取版本 2.0.0 的原理图网表。工具只验证引脚连通需要的字段，不能替代全格式校验、DRC 或制造检查。

- 以 components 中的 props.Designator 和 pinInfoMap 中的原始字符串键标识引脚。每个键须与 number 完全一致。位号不得含点号或问号，大小写冲突拒收。脚号保持原字符串，1、01 与 1C12 含义不同。
- 保留原位号，跨版映射须由使用者给出。重复键、重号、缺失的必要字段与不可判读的网名都不能成为断连证据。
- 非空网名以完全匹配为准。每个空网名都是独立的未标注引脚，不会合并成一个网络。报告中的版本说明来自用户自述。网表不能直接证明布局位移。

## 外部样本交叉检查

在[官方复杂样例的固定版本](https://github.com/easyeda/easyeda-netlist-format/blob/4e3997215e3241ba75d7287fbd4743231e32f7a6/example/easyeda-pro-netlist-example-complex.enet)检查读取能力。原文件 SHA-256 为 `9b358c4b5899638fcd34b4c4ab4dd0f8cf0088d0c90fcb465c5ed86d70175a18`。提取了 496 个器件、2,323 个引脚和 399 个非空网络，另有 214 个引脚的 net 为空。只读检查，不随项目再分发上游样本。本次检查不代替三组自建工程的验收。
