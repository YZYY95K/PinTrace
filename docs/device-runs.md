# 从原理图工程复做七次测量

这一步使用已安装的 Windows 嘉立创 EDA 专业版。若只想核对算法，可直接执行 `python -B -X utf8 tools/accept.py`。制作工程需要在本机新建一份独立模板，使用半离线模式的标准器件库，另在本地工作目录生成 13 份完整快照。程序不会切换全局模式或操作原有工程。参考[原理图生成说明](../tools/fixtures/README.md)。

在仓库根目录执行以下命令。先给本次运行选一个空的报告目录，确保不复用之前的网表缓存。下方 `run-…` 换成生成器打印的本次目录名。

```powershell
python -B -X utf8 tools/fixtures/build.py --series
$run = '.work/fixture-lab/run-…'
python -B -X utf8 tools/fixtures/manifests.py $run
$client = Join-Path $env:LOCALAPPDATA 'Programs\lceda-pro\lceda-pro.exe'
$base = Join-Path $run 'measurements'
if (Test-Path -LiteralPath $base) { throw '本次输出已存在，请使用另一个空目录。' }

foreach ($item in @('cold/A','warm/A','cold/B','warm/B','check/control','reuse/C','reuse/D')) {
    $name = $item.Split('/')[1]
    python -B -X utf8 -m pintrace "$run/project-$name.json" --eda $client --timeout 100 --out "$base/$item" --cache "$base/cache"
    if ($LASTEXITCODE -ne 0) { throw '未能完成此轮分析，请核对诊断。' }
}
python -B -X utf8 tools/accept.py --device $base
```

最后一步会比较每个版本的状态、端点、路径、可达集合、改动组、逐项撤回证据以及缓存统计。缺失的 C05、D02 应保持未知。B 补充对照只添加 B00_control，客户端会复用 B11 的导出结果。两个对照都须恢复网表中真实的跳线连接。

从本机再次创建工程时，客户端内部 ID、工程摘要、客户端启动耗时和图片渲染细节可能改变，不能照搬另一台机器的真实工程目录和标识。若生成器发现不同库版本、资料不全、延迟或其他异常，会停止并保留诊断。不要在个人项目中直接试运行建图脚本。

**分享前检查。** 私有缓存含未经清洗的导出文件。完整工程文件可能带有账号、会话或内部标识。仓库仅纳入从零生成的演示几何图形、清洗后的网表子集、重建过程和去标识的测量结果。
