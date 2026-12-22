"""Simplified, visual-only anonymized Blind Review HTML UI."""

from __future__ import annotations

import json
import random
import re
from pathlib import Path
from typing import Any

import yaml

from evalcore.schemas import GradeResult, JudgeResult


def _preview_caption_tr(img_path: str, custom_captions: dict[str, str]) -> str:
    name = Path(img_path).name
    if name in custom_captions:
        return custom_captions[name]
    m = re.match(r"page-(\d+)\.png$", name)
    if m:
        return f"Sayfa {m.group(1)}"
    return name


def _load_task_visual_meta(root: Path | None, task_id: str) -> tuple[str, dict[str, dict[str, str]], dict[str, str]]:
    if root is None or not task_id:
        return task_id, {}, {}
    task_yaml = root / "tasks" / task_id / "task.yaml"
    if not task_yaml.is_file():
        return task_id, {}, {}
    data = yaml.safe_load(task_yaml.read_text(encoding="utf-8")) or {}
    label = str(data.get("title_tr") or data.get("title") or task_id)
    vmeta: dict[str, dict[str, str]] = {}
    for item in data.get("visual_items") or []:
        iid = str(item.get("id") or "")
        if iid:
            vmeta[iid] = {
                "question": str(item.get("question_tr") or item.get("question") or iid),
                "scope": str(item.get("scope_tr") or item.get("scope") or ""),
            }
    captions = {str(k): str(v) for k, v in (data.get("preview_captions") or {}).items()}
    return label, vmeta, captions


def generate_blind_review_ui(
    study_dir: Path,
    *,
    root: Path | None = None,
    seed: int = 20261209,
    visual_only: bool = True,
) -> Path:
    """Build an offline anonymized blind visual review HTML gallery (zero condition/model leaks)."""
    runs_dir = study_dir / "runs"
    review_dir = study_dir / "review"
    review_dir.mkdir(parents=True, exist_ok=True)
    existing_human = review_dir / "human-decisions.json"
    saved = (
        json.loads(existing_human.read_text(encoding="utf-8"))
        if existing_human.is_file()
        else {}
    )

    task_meta_cache: dict[str, tuple[str, dict[str, dict[str, str]], dict[str, str]]] = {}
    cards: list[dict[str, Any]] = []

    research = root is not None and (root / "specs/plan.yaml").is_file()
    if research:
        from evalcore.evaluation import review_cards

        cards = review_cards(root, study_dir.name)
    elif runs_dir.is_dir():
        for run_dir in sorted(runs_dir.iterdir()):
            jpath = run_dir / "judge.json"
            if not jpath.is_file():
                continue
            judge = JudgeResult.model_validate_json(jpath.read_text(encoding="utf-8"))
            pending_visual = [it for it in judge.visual_items if it.needs_human_review]
            pending_text = [] if visual_only else [it for it in judge.items if it.needs_human_review]
            if not pending_visual and not pending_text:
                continue

            gpath = run_dir / "grade.json"
            previews: list[dict[str, str]] = []
            task_id = ""
            if gpath.is_file():
                grade = GradeResult.model_validate_json(gpath.read_text(encoding="utf-8"))
                task_id = grade.task_id
            if task_id not in task_meta_cache:
                task_meta_cache[task_id] = _load_task_visual_meta(root, task_id)
            task_label, vmeta, captions = task_meta_cache[task_id]

            if gpath.is_file():
                for rel in grade.visual_previews:
                    abs_img = (run_dir / rel).resolve()
                    if abs_img.is_file():
                        previews.append(
                            {
                                "path": str(abs_img),
                                "caption": _preview_caption_tr(str(abs_img), captions),
                            }
                        )

            card_items: list[dict[str, str]] = []
            for it in (*pending_visual, *pending_text):
                loc = vmeta.get(it.item_id, {})
                card_items.append(
                    {
                        "key": f"{judge.blind_code}:{it.item_id}",
                        "item_id": it.item_id,
                        "dimension": it.dimension,
                        "question": loc.get("question", it.question),
                        "scope": loc.get("scope", ""),
                        "kind": "visual" if it.dimension == "visual_design" else "code_adjudication",
                    }
                )

            cards.append(
                {
                    "blind_code": judge.blind_code,
                    "task_id": task_id,
                    "task_label": task_label,
                    "previews": previews,
                    "items": card_items,
                }
            )

    random.Random(seed).shuffle(cards)

    payload_json = json.dumps({"cards": cards, "saved": saved, "research":research},
                              ensure_ascii=False).replace("<", "\\u003c")
    out_path = review_dir / "blind-review.html"
    out_path.write_text(
        f"""<!doctype html>
<html lang="tr">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>CriteriaLoop · Anonim Kör Değerlendirme</title>
<style>
:root {{ font: 15px/1.55 system-ui, -apple-system, sans-serif; color: #16212c; background: #f3f6f8; }}
body {{ margin: 0; padding: 24px; max-width: 1120px; margin-inline: auto; }}
header {{ background: #102530; color: #f2fbfb; padding: 20px 24px; border-radius: 12px; margin-bottom: 14px; display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 12px; }}
.banner-note {{ background: #e8f4f6; color: #0c4d57; border: 1px solid #c5e1e6; padding: 10px 16px; border-radius: 10px; margin-bottom: 18px; font-size: .92rem; }}
button.primary {{ background: #0f9d8a; color: #fff; border: 0; padding: 10px 16px; border-radius: 8px; font-weight: 600; cursor: pointer; }}
.card {{ background: #fff; border: 1px solid #d9e2e8; border-radius: 12px; padding: 20px; margin-bottom: 16px; }}
.meta {{ display: flex; gap: 10px; align-items: center; flex-wrap: wrap; margin-bottom: 12px; }}
.badge {{ background: #e8f4f6; color: #0c4d57; padding: 3px 10px; border-radius: 999px; font-weight: 600; font-size: 0.85rem; }}
.gallery {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(300px, 1fr)); gap: 12px; margin: 12px 0; }}
.gallery figure {{ margin: 0; background: #f8fafb; border: 1px solid #d0dbe2; border-radius: 8px; overflow: hidden; }}
.gallery img {{ width: 100%; display: block; }}
.gallery figcaption {{ padding: 6px 10px; font-size: 0.82rem; font-weight: 600; color: #314351; border-top: 1px solid #e1e9ee; }}
.qrow {{ border-top: 1px solid #e6edf2; padding: 12px 0; display: grid; gap: 8px; }}
.scope {{ font-size: 0.85rem; color: #475b69; }}
.choices {{ display: flex; gap: 8px; flex-wrap: wrap; }}
.choices button {{ border: 1px solid #bccad4; background: #fff; padding: 6px 14px; border-radius: 6px; cursor: pointer; font-weight: 600; }}
.choices button.active[data-val="pass"] {{ background: #12805c; color: #fff; border-color: #12805c; }}
.choices button.active[data-val="partial"] {{ background: #c27803; color: #fff; border-color: #c27803; }}
.choices button.active[data-val="fail"] {{ background: #b42318; color: #fff; border-color: #b42318; }}
input.note {{ padding: 6px 10px; border: 1px solid #cad6df; border-radius: 6px; width: 100%; box-sizing: border-box; }}
</style>
</head>
<body>
<header>
  <div>
    <h1 style="margin:0;font-size:1.4rem;">CriteriaLoop · Kör Değerlendirme</h1>
    <div id="progress" style="opacity:.85;font-size:.9rem;">Koşul, model ve sağlayıcı bilgisi tamamen gizlidir.</div>
  </div>
  <button class="primary" onclick="exportDecisions()">human-decisions.json İndir</button>
</header>
<div class="banner-note">
  Her ölçüt için teslimi incele. Kararını ve gerekçeni kaydet. Araştırma planında Jev görüşü varsa yalnızca danışma amaçlıdır.
</div>
<div id="root"></div>
<script>
const DATA = {payload_json};
const decisions = Object.assign({{}}, DATA.saved);
function escHtml(s) {{
  return String(s).replace(/[&<>"]/g, m => ({{'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}}[m]));
}}
function updateProgress() {{
  let total = 0, done = 0;
  for (const c of DATA.cards) {{
    for (const it of c.items) {{
      total++;
      if (decisions[it.key] && decisions[it.key].decision) done++;
    }}
  }}
  document.getElementById('progress').textContent =
    `Tamamlanan: ${{done}} / ${{total}} madde (${{DATA.cards.length}} kart) · Körlük aktif.`;
}}
function setDecision(key, val, btn) {{
  decisions[key] = Object.assign({{}}, decisions[key], {{ decision: val }});
  for (const b of btn.parentElement.querySelectorAll('button')) b.classList.remove('active');
  btn.classList.add('active');
  updateProgress();
}}
function setNote(key, val) {{
  decisions[key] = Object.assign({{}}, decisions[key], {{ note: val }});
}}
function exportDecisions() {{
  if (DATA.research && DATA.cards.some(c => c.items.some(it =>
      !['pass','fail'].includes(decisions[it.key]?.decision) || !decisions[it.key]?.note?.trim()))) {{
    alert('Her ölçüt için karar ve gerekçe yaz.');
    return;
  }}
  const blob = new Blob([JSON.stringify(decisions, null, 2)], {{ type: 'application/json' }});
  const a = document.createElement('a');
  a.href = URL.createObjectURL(blob);
  a.download = 'human-decisions.json';
  a.click();
}}
function render() {{
  const root = document.getElementById('root');
  if (!DATA.cards.length) {{
    root.innerHTML = '<div class="card">İncelenecek bekleyen madde yok.</div>';
    updateProgress();
    return;
  }}
  for (const card of DATA.cards) {{
    const el = document.createElement('section');
    el.className = 'card';
    const imgs = card.previews.map(p => {{
      const pPath = typeof p === 'string' ? p : p.path;
      const cap = typeof p === 'string' ? '' : (p.caption || '');
      return `<figure><a href="file://${{pPath}}" target="_blank" rel="noopener"><img src="file://${{pPath}}" alt="${{escHtml(cap)}}"></a>${{cap ? `<figcaption>${{escHtml(cap)}}</figcaption>` : ''}}</figure>`;
    }}).join('');
    const label = card.task_label || card.task_id;
    el.innerHTML = `
      <div class="meta">
        <span class="badge">Kör Kod #${{card.blind_code}}</span>
        <span class="badge">${{escHtml(label)}}</span>
        <span class="badge">${{card.previews.length}} görsel</span>
      </div>
      ${{imgs ? `<div class="gallery">${{imgs}}</div>` : ''}}
      ${{card.evidence ? '<pre style="white-space:pre-wrap">' + escHtml(card.evidence) + '</pre>' : ''}}
      <div class="questions"></div>
    `;
    const qbox = el.querySelector('.questions');
    for (const it of card.items) {{
      const cur = (decisions[it.key] || {{}}).decision || '';
      const note = (decisions[it.key] || {{}}).note || '';
      const row = document.createElement('div');
      row.className = 'qrow';
      row.innerHTML = `
        <div><strong>${{DATA.research ? '[Nitel]' : '[Görsel]'}}</strong> ${{escHtml(it.question)}}</div>
        ${{it.scope ? `<div class="scope">${{escHtml(it.scope)}}</div>` : ''}}
        <div class="choices">
          ${{(DATA.research ? ['pass','fail'] : ['pass','partial','fail']).map(v => `<button data-val="${{v}}" class="${{cur===v?'active':''}}">${{v==='pass'?'Geçti':v==='partial'?'Kısmi (0.5)':'Kaldı'}}</button>`).join('')}}
        </div>
        <input class="note" placeholder="Kararın gerekçesi" value="${{escHtml(note)}}">
      `;
      row.querySelectorAll('.choices button').forEach(btn => {{
        btn.onclick = () => setDecision(it.key, btn.dataset.val, btn);
      }});
      row.querySelector('input.note').oninput = e => setNote(it.key, e.target.value);
      qbox.appendChild(row);
    }}
    root.appendChild(el);
  }}
  updateProgress();
}}
render();
</script>
</body>
</html>
""",
        encoding="utf-8",
    )
    return out_path
