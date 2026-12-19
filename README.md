# MWM · 艺术家纹理采风

给定同一位艺术家的历史取景，从新场景中预测选区，并与艺术家实际裁剪比较。

| 目录 | 职责 |
| --- | --- |
| `docs/` | 研究计划与技术报告 |
| `reproduction/` | [MENTIS](https://github.com/mental-world/Mentis) 固定版本、环境脚本、官方复现与归档 |
| `mwm_texture/` | 观察、裁剪、采集与工具协议，仅依赖 Pillow |
| `experiments/` | 艺术家偏好、候选推演、工具复核与四折留一实验 |
| `evaluation/` | 离线配准、指标、像素核验与 HTML 报告，仅依赖 Pillow |

在仓库根目录用 PowerShell 运行。首次执行 `.\reproduction\bootstrap.ps1`，它会准备 `.venv` 和 `external/mentis`。以下命令中 `$py` 指向虚拟环境。

```powershell
$py = '.\.venv\Scripts\python.exe'
& $py -m reproduction.run check
& $py -m unittest discover -s tests
& $py -m experiments.loo
```

数据放在 `data/raw/AZmiruSS/pair1` 至 `pair4`。原图为 `org1.JPG`、`org2.JPG`、`org3.jpg`、`org4.jpg`，选区为同编号的 `extN.jpg`。每折用其他三组示例和一张测试原图。`experiments.loo` 默认只预览分组。

在本机 `.env` 配置 `OPENAI_API_KEY`。以下第一条会向 OpenAI 发送图片并消耗额度，默认使用 `gpt-6-luna`。去掉 `--tools` 可只比较初选。第二条只读取本地数据。

```powershell
& $py -m experiments.loo --run --tools --output outputs/loo_demo
& $py -m evaluation.loo outputs/loo_demo
```

打开 `outputs/loo_demo/index.html` 查看四折对照。单折旧结果可用 `& $py -m evaluation.score <运行目录>` 重评。运行产物和原始素材均保留在本机。
