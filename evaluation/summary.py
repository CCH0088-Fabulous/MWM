"""Local contact sheet and per-scene comparison for a completed experiment."""
from html import escape

NAMES = {"direct": "Direct", "mentis": "MWM 初选", "tools": "工具终选", "full_image": "保留整图"}


def render(summary, reports):
    rows = []
    methods = [m for m in NAMES if m in summary["macro"]]
    for method in methods:
        v = summary["macro"][method]
        rows.append(f"""<tr><th>{NAMES[method]}</th><td>{v['iou']:.3f}</td>
        <td>{v['target_coverage']:.1%}</td><td>{v['prediction_inside_target']:.1%}</td>
        <td>{v['area_ratio']:.1%}</td><td>{v['center_distance_diagonal']:.1%}</td></tr>""")
    sections = []
    for report in reports:
        i = report["pair"]
        history = "、".join(str(n) for n in report["history"])
        def card(image, label, detail):
            src = f"pair{i}/" + escape(image, quote=True)
            return (f'<figure><a href="{src}"><img src="{src}" alt="{label}"></a>'
                    f'<figcaption>{label}<small>{detail}</small></figcaption></figure>')
        cards = [card("reference.png", "艺术家", f"ext{i}")]
        for method in methods:
            if method == "full_image":
                continue
            m = report["systems"][method]
            cards.append(card(m["path"], NAMES[method], f"IoU {m['iou']:.3f}"))
        best = report["best_candidate"]
        info = f"整图 IoU {report['full_image']['iou']:.3f}　·　候选最高 IoU {report['candidates'][best]['iou']:.3f}"
        warnings = [escape(c) for m in report["systems"].values() for c in m["concerns"]]
        warning = "<p>请复查　" + " / ".join(warnings) + "</p>" if warnings else ""
        sections.append(f"""<section><h2>Pair {i}<a href="pair{i}/index.html">查看叠框与操作记录 ↗</a></h2>
        <p>历史组 {history}　·　{info}</p><div class="cards">{''.join(cards)}</div>{warning}</section>""")
    tools = ""
    if summary["tool_attempts"]:
        extra = sum(n > 1 for n in summary["inspections_per_fold"])
        tools = (f"工具成功 {summary['successful_tools']} / {summary['tool_attempts']} 次。"
                 "工具终选先检查 MWM 初选框，再由模型决定是否更换选区。"
                 f"其中 {extra} 折检查了额外视图，{summary['changed_selections']} 折修改了选区。")
    return f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
    <meta name="viewport" content="width=device-width,initial-scale=1">
    <title>四折留一 · AZmiruSS</title><style>
    *{{box-sizing:border-box}} body{{margin:40px auto;padding:0 22px 40px;background:#f7f7f3;
    color:#172e2c;font:16px/1.65 system-ui,'Microsoft YaHei',sans-serif;max-width:1250px}}
    small,p{{color:#49625c}} h1,h2{{margin:8px 0}}a{{color:#00665c}}h2 a{{font-weight:400;font-size:15px;float:right}}
    section{{border-top:1px solid #a7bbb3;padding:18px 0 25px}} .cards{{display:grid;gap:14px;
    grid-template-columns:repeat({len(methods)},minmax(0,1fr))}}figure{{margin:0}}img{{display:block;
    width:100%;height:200px;object-fit:contain;background:#e4e9e4}}figcaption{{margin-top:9px}}
    small{{display:block}}.scroll{{overflow:auto}}table{{width:100%;text-align:right;white-space:nowrap;
    border-collapse:collapse;font-variant-numeric:tabular-nums}}td,th{{padding:10px;border-bottom:1px solid #c9d4cf}}
    th:first-child{{text-align:left}}@media(max-width:800px){{.cards{{grid-template-columns:repeat(2,minmax(0,1fr))}}}}
    </style><small>AZmiruSS　/　{escape(summary['model'])}</small><h1>同一艺术家的四折留一实验</h1>
    <p>每次用三组历史取景预测剩余一组。每个场景等权，各方法使用同一组初始候选。表中数值为四折算术平均。</p>
    <div class="scroll"><table><tr><th>方法</th><th>IoU</th><th>目标覆盖率</th><th>框内命中率</th>
    <th>相对面积</th><th>中心偏移</th></tr>{''.join(rows)}</table></div>
    <p>候选最高 IoU 的平均值为 {summary['best_candidate_mean_iou']:.3f}，由揭晓参考框后计算。{tools}
    相对面积以艺术家选区为基准，中心偏移以整图对角线为基准。点击缩略图打开实际裁剪。</p>
    {''.join(sections)}<p>历史示例在各折间重叠。四个场景只支持逐例比较，无法据此推断跨艺术家的表现。</p>
    <small>记录 {summary['requests']} 次模型请求，合计 {summary['usage']['total_tokens']:,} tokens
    · <a href="summary.json">指标明细</a> · <a href="plan.json">实验分组</a></small></html>"""
