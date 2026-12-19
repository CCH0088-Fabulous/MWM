"""Render one local, inspectable comparison of the models and artist."""
import html


def make_page(folder, report, choices):
    w, h = report["scene_size"]
    gt = report["target_xyxy"]
    systems = report["systems"]
    pair = report["pair"]
    scene_file = report["scene_file"]
    history = "、".join(f"pair{i}" for i in report["history"])
    default = "tools" if "tools" in systems else "mentis"
    names = {"mentis": "MWM 初选", "direct": "Direct", "tools": "MWM 工具终选", "full": "整图基线"}
    def dims(box):
        x, y, r, b = box
        return f"{r-x} × {b-y}"

    def card(name, path, box):
        return (f'<figure><a href="{html.escape(path)}" target="_blank">'
                f'<img src="{html.escape(path)}" alt="{name}"></a>'
                f'<figcaption>{name}<small>{dims(box)}</small></figcaption></figure>')

    def overlay(box, label, cls):
        x, y, r, b = box
        return (f'<span class="frame {cls}" style="left:{100*x/w}%;top:{100*y/h}%;'
                f'width:{100*(r-x)/w}%;height:{100*(b-y)/h}%"><b>{label}</b></span>')

    buttons, views, rows = [], [], []
    for key, item in systems.items():
        active = key == default
        buttons.append(f'<button data-view="{key}" aria-pressed="{str(active).lower()}">{names[key]}</button>')
        views.append(f"""<section id="{key}" {'' if active else 'hidden'}>
        <div class="scene"><img src="{scene_file}" alt="场景">
        {overlay(gt, "艺术家", "gt")}{overlay(item["xyxy"], names[key], "prediction")}</div>
        <div class="stats"><div>交并比<strong>{item['iou']:.3f}</strong></div>
        <div>目标覆盖率<strong>{item['target_coverage']:.1%}</strong></div>
        <div>框内命中率<strong>{item['prediction_inside_target']:.1%}</strong></div>
        <div>面积相对参考<strong>{item['area_ratio']:.1%}</strong></div></div>
        <div class="pair">{card("艺术家 · ext"+str(pair), "reference.png", gt)}
        {card(names[key], item['path'], item['xyxy'])}</div>
        <p>四边偏移（像素，依次为左、上、右、下）　{item['edge_offsets_px']}　正数表示向右或向下。</p>
        </section>""")
    for key, item in {**systems, "full": report["full_image"]}.items():
        grad = item["gradient_overlap"]
        grad_text = f"{grad:.1%}" if grad is not None else "—"
        rows.append(f"""<tr><td>{names[key]}</td><td>{item['iou']:.3f}</td>
        <td>{item['target_coverage']:.1%}</td><td>{item['prediction_inside_target']:.1%}</td>
        <td>{item['width_ratio']:.1%}</td><td>{item['height_ratio']:.1%}</td>
        <td>{item['center_distance_diagonal']:.1%}</td><td>{item['color_overlap']:.1%}</td>
        <td>{grad_text}</td><td>{item['brightness_delta']:+.1f}</td>
        <td>{item['contrast_delta']:+.1f}</td></tr>""")
    trace = report["tool_trace"]
    steps = []
    labels = {"texture_inspect":"检查局部", "texture_capture":"采集", "texture_decide":"判断采用",
              "texture_stop":"结束搜索"}
    for step in trace:
        desc = step.get("reason") or str(step.get("error"))
        meta = step.get("observation", step.get("decision", ""))
        preview = ""
        if "metrics" in step:
            item = step["metrics"]
            meta += f"　IoU {item['iou']:.3f}　覆盖 {item['target_coverage']:.1%}"
            preview = card("实际观察", step["path"], item["xyxy"])
        steps.append(f'<li><strong>{labels.get(step["name"], "调用失败")}</strong>　'
                     f'{html.escape(meta)}<p>{html.escape(desc)}</p>{preview}</li>')
    tool_info = ""
    if trace:
        tool_info = (f'<h2>模型调用记录 · {report["tool_successes"]}/{len(trace)} 成功</h2>'
                     '<p>首框由 MWM 初选指定，后续调整与采集由模型决定。观察图与保存文件已按原图像素复核。'
                     '下方理由来自模型，IoU 为事后本地评分。</p><ol>'+''.join(steps)+'</ol>')
    elif report["tool_run_incomplete"]:
        tool_info = '<p>工具实验未完成，以下仅统计已保存的初选。</p>'
    else:
        tool_info = '<p>本次仅有程序执行的候选裁剪，未进行模型原生工具调用。</p>'
    candidates = []
    for key, cand in choices.items():
        item = report["candidates"][key]
        candidates.append(f'<tr><td>{html.escape(key)}</td><td>{html.escape(cand["description"])}</td>'
                          f'<td>{dims(item["xyxy"])}</td><td>{item["iou"]:.3f}</td></tr>')
    best = report["best_candidate"]
    css = """*{box-sizing:border-box}body{max-width:1120px;margin:42px auto;padding:0 24px 48px;
    background:#f7f7f3;color:#1c3433;font:15px/1.7 system-ui,"Microsoft YaHei",sans-serif}
    h1,h2{line-height:1.35;margin:10px 0 16px}h1{font-size:32px}h2{font-size:21px;border-top:1px solid #b9c8c3;
    padding-top:26px;margin-top:34px}small,p{color:#4f6562}small{font-size:13px}nav{display:flex;gap:8px;
    margin:20px 0;flex-wrap:wrap}button{border:1px solid #97aca9;padding:10px 18px;cursor:pointer;
    font:inherit;background:none;color:inherit;border-radius:6px}button[aria-pressed=true]{color:white;background:#123f3b}
    .scene{position:relative;max-width:100%;margin:auto}img{display:block;width:100%;height:auto}
    .frame{position:absolute;outline:1px solid white;border:3px solid var(--mark)}
    b{position:absolute;background:var(--mark);color:white;padding:2px 6px;font-size:12px;white-space:nowrap}
    .gt{--mark:#00775f}.gt b{bottom:0;left:0}.prediction{--mark:#bf491d}.prediction b{top:0;right:0}
    .pair{display:grid;grid-template-columns:1fr 1fr;gap:16px}figure{margin:0;min-width:0}
    figure a{background:#e7ebe6;display:grid;align-items:center;height:clamp(180px,24vw,320px)}
    figure img{max-height:clamp(180px,24vw,320px);object-fit:contain}figcaption{display:flex;
    justify-content:space-between;margin:10px 0}ol figure{max-width:580px}ol figure a{height:auto}
    li{padding:10px 0}li p{margin:6px 0}.stats{display:grid;grid-template-columns:repeat(4,1fr);
    padding:20px 0;gap:12px;font-size:14px}.stats strong{display:block;font-size:26px;font-weight:600}
    .scroll{overflow:auto}table{width:100%;border-collapse:collapse;text-align:right;font-variant-numeric:tabular-nums}
    td,th{padding:10px 9px;border-bottom:1px solid #cbd5d1;white-space:nowrap}td:first-child,th:first-child{text-align:left}
    th{font-size:13px;color:#4f6562}footer{margin-top:32px}a{color:#145a52}
    @media(max-width:680px){body{padding:0 14px}.stats{grid-template-columns:1fr 1fr}.pair{grid-template-columns:1fr}
    h1{font-size:25px}.frame{border-width:2px}b{font-size:10px}}"""
    body = f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
    <meta name="viewport" content="width=device-width,initial-scale=1"><title>取景对照 · Pair {pair}</title>
    <style>{css}</style><small>AZmiruSS　/　PAIR 0{pair}　·　{html.escape(report['model'])}</small>
    <h1>艺术家与模型的取景对照</h1>
    <p>历史示例为同一艺术家的 {history}。当前视野为 org{pair}（{w} × {h}），ext{pair} 仅用于本地评分。
    绿色框标出艺术家选区，橙色框标出模型选区。点击下方裁剪图可查看原尺寸文件。</p>
    <nav>{''.join(buttons)}</nav>{''.join(views)}
    <h2>取景与视觉特征</h2><div class="scroll"><table><tr>
    <th>方法</th><th>IoU</th><th>目标覆盖</th><th>框内命中</th><th>相对宽度</th><th>相对高度</th>
    <th>中心偏移</th><th>颜色重合</th><th>梯度重合</th><th>亮度差</th><th>对比度差</th></tr>
    {''.join(rows)}</table></div>
    <p>目标覆盖率和框内命中率分别以艺术家和模型选区为分母。宽高比值以艺术家选区为基准。
    中心偏移除以整图对角线。整图基线表示直接保留整个 org{pair}。</p>
    <details><summary>视觉指标的解释与限制</summary>
    <p>两框均从同一原图取像素，避免 JPEG 再压缩影响。颜色重合使用 RGB 各 6 档的联合直方图交集。
    梯度重合使用水平和垂直相邻像素的灰度绝对差，各自分 8 档后取直方图交集均值。
    亮度差与对比度差为模型减参考的灰度均值和标准差，灰度范围为 0 到 255。
    这些统计量不包含物体语义或构图位置，高重合不能代表艺术家一定认可。</p></details>
    {tool_info}
    <h2>初选候选</h2><div class="scroll"><table><tr><th>编号</th><th>模型描述</th><th>尺寸</th><th>IoU</th></tr>
    {''.join(candidates)}</table></div><p>事后与参考框重叠最多的候选为 {best}。候选排序时没有使用参考框。</p>
    <footer><small>本目录记录 {report['requests']} 次模型调用 · {report['usage']['total_tokens']:,} tokens
    · <a href="metrics.json">下载指标明细</a> · <a href="{scene_file}">查看原始视野</a></small></footer>"""
    body += """<script>for(const button of document.querySelectorAll('button'))button.onclick=()=>{
    for(const b of document.querySelectorAll('button'))b.setAttribute('aria-pressed',b===button);
    for(const view of document.querySelectorAll('section'))view.hidden=view.id!==button.dataset.view;
    }</script></html>"""
    (folder/"index.html").write_text(body, encoding="utf-8")
