# 从本地工程导出网表

清单中有 `project` 项时，PinTrace 通过嘉立创 EDA 专业版桌面客户端读取原理图。只分析已有 `.enet` 快照时无需启动客户端。两种输入可以出现在同一份[快照清单](contract.md)里。

## 准备快照

先保存工程，停止编辑，再为每个版本保留独立的完整目录。专业版的 `.eprj3` 是入口文件，图页源文件和关联资料位于同级目录。编辑器会双向同步打开的目录。请勿只复制入口文件，也请把缓存和报告保存在工程目录之外。详见[官方 CLI 指南第 9.1 节](https://prodocs.lceda.cn/docs/cli-for-ai.md)。

```text
snapshots/
  v01/
    Board.eprj3
    sch/
      Main/
        P1.esch2
        Main.ecfg
  v02/
    Board.eprj3
    sch/
      Main/
        P1.esch2
```

把 `snapshots/v01/Board.eprj3` 填入清单的 `project` 字段。保留原有子目录、配置和其他设计文件。示意目录不列出所有可选文件。

- 每个快照目录只能有一个工程入口，需包含 `sch` 下的 `.esch2` 图页。支持一份原理图及其图页，存在多份原理图时不猜选。目录内的其他普通文件也会进入副本和摘要。
- 选择本地独立目录。检查拒收文件系统根目录、用户主目录、UNC 路径、符号链接、Windows 重解析点、特殊文件、嵌套工程和含版本库或依赖目录的混合目录。每份快照最多 10,000 个文件和目录项，总文件量至多 512 MiB。导出网表上限为 32 MiB。这些是工具的处理范围。
- 只使用可信快照。临时副本用于隔开编辑器写入，不能充当运行不可信工程的安全沙箱。不要在运行期间更改工程、切换客户端模式或操作隐藏窗口。

## 核对本地客户端

需要 Python 3.10 或更高版本，只使用标准库。请使用本机可信安装的专业版可执行文件。以下 PowerShell 命令适用于 Windows 的常见安装位置，可按实际位置调整。先启动桌面客户端，再检查命令帮助和本机桥接状态。

```powershell
$client = Join-Path $env:LOCALAPPDATA 'Programs\lceda-pro\lceda-pro.exe'
Get-AuthenticodeSignature -FilePath $client | Select-Object Status
& $client --help
& $client doctor | ConvertFrom-Json | Select-Object -ExpandProperty value | Select-Object connected, versionMatch, bridgeVersion
& $client mode query | ConvertFrom-Json | Select-Object -ExpandProperty value | Select-Object mode
& $client doc api --class-name SCH_ManufactureData --method-name getNetlistFile
```

核对签名、`connected`、`versionMatch` 和版本号。开发时参考 Windows 版 `4.1.128.eafc08c8` 的命令帮助。只允许 `OFFLINE` 和 `HALF_OFFLINE`。根据[专业版客户端说明](https://prodocs.lceda.cn/cn/faq/client/)，两种模式都将个人工程保存在本地，半离线仍可使用云端系统库。PinTrace 不切换全局模式，不请求云端库、上传工程或下单，也无法保证半离线客户端没有自己的网络活动。

## 在 Python 中使用

在仓库根目录运行，按实际位置填写客户端和工程入口。以下示例在内存中核验原始网表，仅打印文件长度与源工程复核结果。

```python
import os
from pathlib import Path
from pintrace.exporter import EdaExporter, ExportError, project_digest

client = Path(os.environ["LOCALAPPDATA"]) / "Programs/lceda-pro/lceda-pro.exe"
project = Path("snapshots/v01/Board.eprj3")
exporter = EdaExporter(client, timeout=90)
try:
    digest = project_digest(project)
    data = exporter.export(project)
    print("网表字节数", len(data), "源工程一致", project_digest(project) == digest)
except ExportError as error:
    raise SystemExit(f"{error.code} {error.message}") from None
```

构造实例不会启动进程。`identity()` 核对命令行和桥接版本，返回含导出协议及网表版本的字符串。`project_digest()` 对排序后的相对路径、文件类型、文件长度和全部文件原始内容计算 SHA-256。目录项也在摘要内，绝对路径和修改时间不参与计算。副本和原工程可以放在不同父目录中。导出前后会重新核对源摘要。该检查无法锁住外部编辑器，也无法发现短暂修改后完全复原的内容。

## 导出与失败处理

1. 验证工程边界后在系统临时目录创建独立副本，核对摘要。只有副本的入口路径会传给 `open --headless --path`。用已有窗口标识排除复用，核对返回的隐藏窗口和副本绝对路径，不按标题选择窗口。
2. 在打开副本前后分别核对运行模式。通过 `invoke --code-file -` 将内置、固定的异步函数体传给新窗口。等待工程就绪，逐页打开、等待加载、激活，核对工程、图页与标签，调用 [waitForAllDocsConsistent](https://prodocs.lceda.cn/cn/api/reference/pro-api.sch_document.waitforalldocsconsistent.html) 等待画布一致。只在检查通过后调用 [getNetlistFile](https://prodocs.lceda.cn/cn/api/reference/pro-api.sch_manufacturedata.getnetlistfile.html) 获取 `'snapshot', 'JLCEDA'` 对应的内存文件。
3. 校验文件长度和 UTF-8 JSON 的 `version`、`components`，返回原始 `.enet` 字节，不重排 JSON。不同导出顺序可能导致相同连接得到不同的文件摘要。完整的连通性字段检查见[网表读取与边界](enet.md)。
4. 即使导出失败也会尝试用 `session close --session … --destroy` 关闭本次创建的隐藏窗口，并清理临时副本。只读查询的其他窗口信息不保存。打开命令丢失响应时，仅凭本次新增、来源为 CLI、确认为隐藏窗口和副本路径完全匹配的唯一记录回收。无法核实归属时不会强制关闭窗口。

`timeout` 是每条命令的等待时间，单位为秒，默认 90。超时后客户端内部操作可能还在继续。若收到 `EDA_CLEANUP` 或 `PROJECT_TEMP`，请核对本地客户端状态及系统临时目录中的 `pintrace-` 副本。进程被强制终止或客户端失去响应时，无法保证自动回收完成。不要据窗口标题关闭其他项目。

错误提供稳定的 `code` 和中文 `message`，不转发客户端原文。原始网表和缓存可能包含设计资料或本机工程标识，请留在受控的本地目录。导出失败代表这一版缺少可用证据，不能据此判定断连。

## 两次独立重开实测

2026 年 12 月 16 日在 Windows 版 `4.1.128.eafc08c8` 的半离线模式下，使用本工具专门制作的一份单页原理图，连续在系统临时目录建立两个全新的副本。每次独立打开、导出、关闭，再复核源目录。没有切换全局模式。

| 复核项 | 第一个副本 | 第二个副本 |
| --- | ---: | ---: |
| 等待工程时总共调用 `invoke` 的次数 | 3 | 2 |
| 实际调用网表导出接口的次数 | 1 | 1 |
| JLCEDA 网表版本 | 2.0.0 | 2.0.0 |
| 原始网表字节数 | 26,620 | 26,620 |
| 器件、引脚、网络数 | 9、18、5 | 9、18、5 |
| 源目录复核及隐藏窗口关闭核验 | 通过 | 通过 |
| 单次导出耗时 | 24.363 秒 | 23.032 秒 |

两次结果均符合预先列出的五组网络。JSON 解析后逐字段比较，唯一差异是顶层 `projectId`。版本和桥接检查耗时 4.179 秒，含额外核验的连续两次运行共 51.576 秒。耗时是本机一次记录，受客户端启动和设备负载影响。该复核没有验证多图页、全离线或其他客户端版本。

实测遇到过隐藏窗口已创建、当前工程还未加载的情况。这时 `waitForReady` 可能立即返回失败。工具仅在明确收到“未取得当前工程，尚未调用导出接口”时，在同一新窗口重试，含首次共最多四次 `invoke`。若图页未就绪、焦点改变、导出报错、响应损坏或命令超时，直接放弃本版结果并清理，不盲目重复导出。

在仓库根目录运行 `python -B -X utf8 -m unittest -v tests.test_exporter` 可复查模拟客户端的正常路径和异常处理。测试自行生成临时资料，不会启动 EDA。
