"use strict"
const $ = (s) => document.querySelector(s),
  $$ = (s) => [...document.querySelectorAll(s)]
const app = $("#app"),
  dlg = $("dialog"),
  ticket = $("meta[name=studio]").content
const browserMode = typeof window.studioBrowserApi === "function"
const e = (v) =>
  String(v ?? "").replace(
    /[&<>"']/g,
    (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c],
  )
const n = (v) => Number(v).toLocaleString("tr-TR")
const btn = (label, act, v = "", cls = "") =>
  `<button type="button" data-do="${act}" data-v="${e(v)}" class="${cls}">${e(label)}</button>`
const link = (href, label, cls = "button") => `<a class="${cls}" href="#${e(href)}">${e(label)}</a>`
const pill = (t) => `<span class="pill">${e(t)}</span>`
const hint = (t, cls = "soft") => `<div class="hint ${cls}">${e(t)}</div>`
const head = (tag, title, sub = "") =>
  `<div class="over">${e(tag)}</div><h1>${e(title)}</h1><p class="muted">${e(sub)}</p>`
const names = {
  case: "Vaka doğrulaması",
  smoke: "Yerel doğrulamayı başlat",
  freeze: "Planı sabitle",
  anchors: "Jev’i örneklerle sına",
  anchor_review: "Hakem kontrolü geçmedi",
  first: "İlk koşu",
  run: "Kalan koşular",
  retry: "Altyapı hataları ve eksik koşular",
  grade: "Gizli testleri çalıştır",
  trace: "İşlem kayıtlarını incele",
  judge: "Jev görüşü al",
  human: "Nitel ölçütleri incele",
  report: "Raporları üret",
  check: "Kalibrasyonu değerlendir",
  review: "Soruları değerlendir",
  done: "Raporları aç",
  drift: "Yeni sürüm hazırla",
}
const desc = {
  smoke:
    "Doğru, alternatif ve hatalı çözümleri Docker içinde çevrimdışı sına. Önce maliyet ve kota ayarlarını gözden geçir.",
  freeze:
    "Görevler, model ayarları ve Docker imajı bu sürüm için sabitlenir. Değişiklik için yeni sürüm gerekir.",
  anchors: "İkinci geçişte sıra ters çevrilir. Her örnekte iki geçiş de beklenen etiketi en az %80 olasılıkla seçmeli.",
  anchor_review: "Kayıtlı yanıtları çevrimdışı incele. Eksik kayıtları yedekten geri yükle. Kalite puanı ve ana çalışma bekliyor.",
  first:
    "Tüm grubu çalıştırmadan önce tek denemeyle başla. Hesap erişimlerini ve model adlarını kontrol et.",
  run: "Mevcut kayıtları koruyarak kalan denemeleri çalıştır.",
  retry: "Altyapı kaynaklı hataları ve eksik denemeleri yeniden çalıştır. Ek kullanım doğabilir.",
  grade: "Çözümler izole ortamda gizli kontrollerden geçer.",
  trace: "Ajanın adımlarını kayıtlar üzerinden incele.",
  human: "Teslimi ve varsa Jev görüşünü incele. Her ölçüt için gerekçeli kararını kaydet.",
  judge: "Her çözümü kimliğini gizleyerek Jev’e iki sırayla gönder. Puan ve insan incelemesi, sabitlenen plana göre uygulanır.",
  report: "Türkçe ve İngilizce raporlarla veri dosyalarını üret.",
  check: "Kanıtları ve referansları doğrula. Tavan, taban ve ölçüm sorunlarını incele.",
  review:
    "Her soru için gerekçeli karar kaydet. Ana çalışmadan önce planlayıcıdaki yeterlilik uyarılarını incele.",
  done: "Pilot ve ana koşu sonuçlarını ayrı incele. Yayımlamadan önce eksikleri ve gerilemeleri kontrol et.",
  drift: "Sabitlenmiş girdiler değişti. Özgün sürümü geri yükle veya yeni bir sürüm oluştur.",
}
const decisions = {
  approve: "Onayla",
  exception: "Gerekçeli istisna",
  revise: "Düzelt",
  repeat: "Tekrarla",
  exclude: "Çıkar",
  reject: "Reddet",
}
const phase = (k) => (k === "main" ? "Ana koşu" : "Pilot")
let library,
  project,
  id,
  archive,
  generation = 0,
  blob,
  timer,
  poll,
  draft,
  draftStep
async function api(op, data = {}) {
  if (browserMode) return window.studioBrowserApi({op, ...data})
  const response = await fetch("/api", {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-Studio": ticket, ...(["preview-restore", "restore"].includes(op) ? {"X-Studio-Backup": "1"} : {}) },
    body: JSON.stringify({ op, ...data }),
  })
  const val = await response.json()
  if (!response.ok) throw Error(val.error || "Oturumu yenile.")
  return val
}
function notify(t) {
  clearTimeout(timer)
  $("#notice").hidden = false
  $("#notice").textContent = t
  timer = setTimeout(() => ($("#notice").hidden = true), 7000)
}
function modal(title, body) {
  $("#dialog-title").textContent = title
  $("#dialog-body").innerHTML = body
  dlg.showModal()
}
function save(name, data) {
  const a = document.createElement("a")
  a.href = URL.createObjectURL(new Blob([data], { type: "text/plain;charset=utf-8" }))
  a.download = name
  a.click()
  setTimeout(() => URL.revokeObjectURL(a.href), 2000)
}
function renderText(text) {
  const pieces = text.split(/\n{2,}/)
  const inline = (s) =>
    e(s)
      .replace(/\[([^\]]+)\]\([^)]+\)/g, "$1")
      .replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>")
      .replace(/\x60([^\x60]+)\x60/g, "<code>$1</code>")
  return pieces
    .map((block) => {
      const lines = block.split("\n")
      if (lines.length > 1 && lines[0].startsWith("|") && /^\|[-: |]+\|/.test(lines[1])) {
        return (
          '<div class="scroll"><table>' +
          lines
            .filter((v, i) => i !== 1 && v.trim())
            .map(
              (v, i) =>
                "<tr>" +
                v
                  .split("|")
                  .slice(1, -1)
                  .map((cell) => (i ? `<td>${inline(cell)}</td>` : `<th>${inline(cell)}</th>`))
                  .join("") +
                "</tr>",
            )
            .join("") +
          "</table></div>"
        )
      }
      return lines
        .map((l) =>
          /^#{1,2} /.test(l)
            ? `<h2>${inline(l.replace(/^#+ /, ""))}</h2>`
            : l.startsWith("### ")
              ? `<h3>${inline(l.slice(4))}</h3>`
              : `<p>${inline(l)}</p>`,
        )
        .join("")
    })
    .join("")
}
function archiveTiles() {
  return `<div class="cols">${library.archives.map((x) => `<a class="tile" href="#archive/${x.id}"><div class="row"><span class="over">Arşiv</span><span class="arrow">↗</span></div><h3>${e(x.title)}</h3><small>${x.rounds ? n(x.rounds) + " kalibrasyon turu · " : ""}Raporları aç</small></a>`).join("") || hint("Kütüphane dosyasıyla geçmiş raporlarını ekleyebilirsin.")}</div>`
}
function home() {
  const items = library.items.filter((x) => !x.error),
    x = items.at(-1)
  let focus = ""
  if (x) {
    const p = project.plan,
      c = project.costs,
      s = project.state
    focus = `<section class="hero"><div><div class="over">Son eklenen araştırma · v${p.revision}</div><h2>${e(x.title)}</h2><p>${e(p.hypothesis)}</p><div class="actions">${link("study/" + x.id, "Araştırmayı aç →")}${link("study/" + x.id + "/plan", "Planlayıcı", "link")}</div></div>
 <div class="amount"><div class="over">Planlanan iş yükü</div><div class="metrics"><div><b>${x.questions}</b><small>Soru</small></div><div><b>${x.models}</b><small>Profil</small></div><div><b>${n(c.runs)}</b><small>Koşu</small></div></div><div class="split"><i style="width:${(100 * c.pilot) / c.runs}%"></i></div><div class="row"><small>Pilot · ${n(c.pilot)}</small><small>Ana koşu · ${n(c.main)}</small></div><p class="compact">${s ? historyStatus(s) : "Kayıtları incele"}</p></div></section>`
  }
  return (
    head(
      "Çalışma alanı",
      "Araştırmalarım",
      "Haftalık deneylerini tasarla, çalıştır ve sonuçlarını incele.",
    ) +
    (browserMode ? hint("Tarayıcıda planla ve kaydet. Pilot doğrulaması ve gerçek koşular için yerel Studio’yu kullan.") + link("help", "Yerel Studio’ya aktarım") : "") +
    focus +
    (library.drafts.length ? `<h2>Taslaklar</h2><div class="cols">${library.drafts.map((p,i) => link("draft/" + library.draft_ids[i], (p.topic || "İsimsiz taslak") + " · v" + p.revision + " · " + (p.wizard_step || 1) + ". adımdan devam et", "tile")).join("")}</div>` : "") +
    `<details class="section"><summary>Koşu bütçesi araçları</summary>${link("budget", "Örnek hesap")}${x ? link("study/" + x.id + "/budget", "Son çalışmanın bütçesi") : ""}</details>` +
    `<div class="row section"><h2>Çalışmalar ve sürümler</h2>${pill(library.items.length + " kayıt")}</div><div class="cols">${library.items.map((y) => (y.error ? hint(y.title + " · Plan okunamadı", "warn") : `<a class="tile" href="#study/${y.id}"><div class="row"><h3>${e(y.title)}</h3>${pill("v" + y.version)}</div><small>${e(y.name)} · ${n(y.runs)} koşu planlandı</small></a>`)).join("") || link("new", "İlk araştırmanı oluştur →", "tile")}</div><div class="row section"><h2>Geçmiş araştırmalar</h2>${link("history", "Tümünü gör →", "quiet")}</div>` +
    archiveTiles()
  )
}
function archivePage() {
  return (
    head(
      "Arşiv · Salt okunur",
      archive.title,
      "Orijinal sonuçlar korunuyor. Bu kayıtlar yeni deneylerde kullanılmaz.",
    ) +
    `<div class="tabs">${Object.keys(archive.docs)
      .map((k) => btn(k === "RAPOR.md" ? "Türkçe rapor" : "English report", "archive-file", k))
      .join(
        "",
      )}${archive.rounds.length ? btn(archive.rounds.length + " kalibrasyon turu", "rounds") : ""}${link("history", "← Geçmiş", "right")}</div><section id="archive" class="card report"></section>`
  )
}
function archived(name) {
  const text = archive.docs[name]
  $("#archive").innerHTML = btn("Orijinali indir", "export-archive", name, "right") + renderText(text)
}
function taskCard(t) {
  return `<div class="lines"><small>${e(t.task)}</small><h3>${e(t.label)}</h3><p>${e(t.reason)}</p><p><strong>Öneri</strong> · ${e(t.advice)}</p>${t.task_note ? hint(t.task_note) : ""}</div>`
}
function rounds() {
  $("#archive").innerHTML =
    `<h2>Kalibrasyon geçmişi</h2><p>Bu incelemeler geçmiş verilerden üretildi. Canlı onay yerine geçmez.</p>` +
    archive.rounds
      .map(
        (r) =>
          `<details class="card"><summary>${e(r.study)} · ${r.valid}/${r.planned} geçerli gözlem</summary><div class="stack section">${r.tasks.map(taskCard).join("")}</div></details>`,
      )
      .join("")
}
function pilotVolume(p) {
  const arms = p.pilot_scope === "standard" ? 1 : p.arms.length
  return p.task_ids.length * p.profiles.length * arms * p.pilot_repeats
}

function pilotCoverage(p) {
  if (p.pilot_scope !== "standard") return "<small>Tam kapsamlı pilot · Her vaka, profil ve yöntem denenir.</small>"
  const m = p.profiles.length, a = p.arms.length
  if (!m || a < 2) return ""
  const rows = p.task_ids.flatMap((task, i) => p.profiles.map((model, j) => {
    const index = (i * (m % a || 1) + j) % a
    const other = p.arms.filter((_, k) => k !== index).map(x => x.id).join(", ")
    return '<p>' + e(task) + ' · ' + e([model.provider, model.id, model.effort].join("/")) +
      '<br>Denenir · ' + e(p.arms[index].id) + ' · Atlanır · ' + e(other) + '</p>'
  }))
  return '<details><summary>Standart pilot · Yöntem dağılımı</summary>' + rows.join("") +
    '<small>Her vaka ve profilde bir yöntem denenir. Ana koşu tüm yöntemleri içerir.</small></details>'
}

function budgets(c, p) {
  return `<h2>Plan sınırları</h2><p class="muted compact">Önceden belirlediğin üst sınırlar. Gerçek harcama ve kalan hesap kotası ayrıca izlenir.</p>
 <div class="section row"><strong>Koşu</strong><b>Plan ${n(c.runs)} · Sınır ${n(p.max_runs)}</b></div><meter value="${c.runs}" max="${p.max_runs}"></meter><small>${n(c.pilot)} pilot + ${n(c.main)} ana koşu</small>
 ${pilotCoverage(p)}
 <details><summary>Bir koşu neyi sayıyor?</summary><p>Bir modelin bir soruyu bir yöntemle bir kez denemesi. Aynı koşu içinde birden fazla ajan çağrısı olabilir.</p></details>
 ${p.judge ? `<div class="section row"><strong>Jev isteği</strong><b>Plan ${n(c.judge_calls)} · Sınır ${n(p.max_judge_calls)}</b></div><meter value="${c.judge_calls}" max="${p.max_judge_calls}"></meter>
 <small>${n(c.runs)} çözüm × 2 + ${p.task_ids.length} soru × 8</small>
 <details><summary>Jev ne yapıyor?</summary><p>Jev seçili nitel ölçütler için iki kez görüş verir. Her soru için sonucu bilinen dört örneği de iki kez inceler.</p></details>` : hint("Jev kapalı · 0 istek · $0 · Hakem kalibrasyonu uygulanmıyor.")}
 ${c.runs > p.max_runs || c.judge_calls > p.max_judge_calls ? hint("Plan sınırı aşılıyor. Planı veya sınırları gözden geçir.", "warn") : hint("Bu plan belirlediğin sınırlar içinde. Yeniden denemeler ek kullanım doğurabilir.")}`
}

function studyHeader(tab) {
  const p = project.plan
  return `<div class="row"><div>${head("Araştırma · v" + p.revision, p.topic, p.name + "  /  " + p.task_ids.length + " soru · " + p.arms.length + " yöntem · " + p.profiles.length + " profil")}</div><div class="actions">${btn("Yenile", "refresh")}${link("revise/" + id, "Yeni taslak")}</div></div>
 <div class="actions">${tab === "flow" ? "" : link("study/" + id, "← Araştırmaya dön")}
 <details class="tools"><summary>Araçlar ve kayıtlar</summary><div class="tabs">${Object.entries({
   setup: "Sorular ve yöntemler",
   providers: "Sağlayıcılar",
   budget: "Koşu bütçesi",
   costs: "Maliyet",
   plan: "Planlayıcı",
   review: "Kararlar",
   panels: "Ek hakem",
   reliability: "Güvenilirlik",
   reports: "Raporlar",
 })
   .map(([k, v]) => link("study/" + id + "/" + k, v, k === tab ? "active" : ""))
   .join("")}</div></details></div>`
}
function executionNote(s) {
  const opts = s.execution
  if (!opts) return ""
  const session = opts.subscription_only ? "Yalnızca abonelik oturumu" : "Yapılandırılmış model oturumu"
  const wait = opts.auto_wait ? "Otomatik kota bekleme açık" : "Otomatik kota bekleme kapalı"
  return `<small>${session} · ${wait}</small>`
}
function quotaNote(r) {
  return Object.entries(r.waiting || {}).map(([provider, until]) =>
    hint(e(provider) + " · Kota bekleniyor. Sonraki deneme en erken " + new Date(until * 1000).toLocaleString("tr-TR"), "warn"),
  ).join("")
}
function anchorDetails(check) {
  if (!check || check.state === "pending") return ""
  if (check.state === "disabled") return "<small>Jev kapalı · Hakem kalibrasyonu uygulanmıyor.</small>"
  const reasons = {
    missing: "Eksik kayıt",
    invalid: "Teknik hata veya değişmiş kayıt",
    disagreement: "Geçişler çelişiyor",
    wrong_choice: "Yanlış etiket",
    low_probability: "Seçilen etiketin olasılığı %80’in altında",
  }
  const labels = {pass: "Geçti", partial: "Kısmen", fail: "Kaldı"}
  const answer = (p) => p.error ? reasons[p.error] : labels[p.choice] + " · %" + (p.probability * 100).toLocaleString("tr-TR", { maximumFractionDigits: 10 })
  const failed = check.items.filter((x) => x.issues.length)
  const stats = check.diagnostics
  const title = {
    passed: "Hakem kontrolü geçti",
    failed: "Hakem kontrolü geçmedi",
    invalid: reasons.invalid,
    incomplete: "Eksik hakem kanıtı",
  }[check.state]
  if (!check.items.length) return hint(title, "danger")
  return `<details ${failed.length ? "open" : ""}><summary>${title} · ${check.items.length - failed.length}/${check.items.length} ölçüt çifti geçti</summary>
    ${stats ? '<p>Geçen örnek · ' + stats.passed_examples + '/' + stats.examples +
      ' · Doğru etiket · ' + stats.correct_choices + '/' + stats.valid_choices +
      ' · %80 altında · ' + stats.below_threshold +
      ' · Tutarlı çift · ' + stats.consistent_pairs + '/' + stats.complete_pairs + '</p>' : ''}
    <small>Yalnız geçerli yanıtlar sayılır. Aynı örneğin iki geçişi bağımsız değildir. İki geçişte de doğru etiket ve en az %80 seçilme olasılığı gerekir. Gelecekteki hata oranı bu örneklerden hesaplanamaz.</small>
    ${(failed.length ? failed : check.items).map((x) =>
      `<p><b>${e(x.task)} · ${e(x.anchor)} · ${e(x.id)}</b><br>Beklenen · ${labels[x.expected]}<br>
       1. geçiş · ${answer(x.passes[0])}<br>2. geçiş · ${answer(x.passes[1])}
       ${x.issues.length ? "<br>" + x.issues.map((i) => reasons[i]).join(" · ") : ""}</p>`
    ).join("")}</details>`
}

const wizardSteps = [
  ["Araştırma konusu", "Sorunu ve başarı ölçütünü yaz."],
  ["Vakalar", "Vaka bankasından veya örneklerden görev seç."],
  ["Araştırma koşuları ve planı", "Yöntemleri, tekrarları ve sınırları belirle."],
  ["Modeller ve hakem", "Ajan modellerini seç. Değerlendirme yöntemini belirle."],
  ["Pilot", "Planı doğrula ve sabitle. Küçük bir deneme yap, kanıtları topla."],
  ["Kalibrasyon", "Pilot kanıtlarını ve öneriyi incele. Gerekçeli kararını kaydet."],
  ["Ana koşu", "Onaylanan planı ayrı bir çalıştırma onayıyla uygula."],
  ["Değerlendirme, rapor ve nihai sonuç", "Kanıtları değerlendir, raporu üret ve nihai sonucu incele."],
]

function studyStep(s) {
  if (s.phase === "main")
    return ["grade", "trace", "human", "judge", "report", "done"].includes(s.action) ? 8 : 7
  return ["review", "check"].includes(s.action) ? 6 : 5
}

function progress(step, done = false, modelPending = false) {
  return wizardSteps.map(([title], i) => {
    const current = i + 1 === step && !done
    const checked = (i + 1 < step || done) && !(modelPending && i === 3)
    return `<div class="step ${checked ? "checked" : current ? "current" : ""}" ${current ? 'aria-current="step"' : ""}>
      <span class="number">${checked ? "✓" : i + 1}</span><div>${title}</div></div>`
  }).join("")
}

function freezeNote(s) {
  if (!s.agent_cost) return ""
  const agent = s.agent_cost?.usd
  const model = agent != null ? usd(agent) : s.execution.subscription_only ? "abonelik kotası" : "hesaplanamıyor"
  const judge = s.jev_cost ? " · Tüm plan için Jev " + (s.jev_cost.usd == null ? "hesaplanamıyor" : usd(s.jev_cost.usd)) : ""
  return hint(phase(s.phase) + " · Ajan tahmini " + model + judge +
    (s.needs_costs ? ". Sabitlemeden önce ücret ve kullanım bilgilerini tamamla." : ""),
    s.needs_costs ? "warn" : "soft")
}

function usageNote(s) {
  if (!s.paid) return ""
  const jev = ["judge", "anchors"].includes(s.action)
  const cost = s.estimate
  const amount = cost?.low != null ? usd(cost.low) + " – " + usd(cost.high)
    : cost?.usd != null ? usd(cost.usd) : !jev && s.execution.subscription_only ? "abonelik kotası · USD karşılığı bilinmiyor" : "henüz hesaplanamıyor"
  return hint(n(s.volume) + (jev ? " Jev isteği" : " model koşusu") +
    " · Tahmini maliyet " + amount + ". " +
    (jev
      ? "TypeSafe Jev’e görev, varsa değişiklik isteği, kimliksiz örnek veya çıktı, sorular ve kurallar gönderilir. Beklenen etiket ve kimlik eşleştirmesi yerelde kalır."
      : "Seçtiğin sağlayıcılara görev, talimatlar, ilgili çalışma dosyaları ve araç çıktıları gönderilebilir. Tahmin model ve yöntem başına girdiğin kullanıma dayanır.") +
    " Yeniden denemeler ayrıca ücretlenebilir.", "warn")
}

function functionalSummary(s) {
  const r = s.functional
  const note = s.quality_waiting ? hint("Yerel testler ayrı değerlendirilir. Jev kalibrasyonu geçmeden kalite puanı, toplam puan ve ana koşu bekler.", "warn") : ""
  if (!r) return note
  const show = (ok) => ok ? "Geçti" : "Kaldı"
  return note + `<details open><summary>İşlevsel pilot · ${r.full_successes}/${r.runs.length} tam başarı</summary>
  <p>Gerileme görülen ${r.with_regression} · Tamamlanmayan ${r.incomplete}</p>
  ${r.runs.map(x => `<div class="section"><b>${e(x.task)} · ${e(x.model)} · ${e(x.arm)}</b>
    <small>İlk teslim · ${show(x.initial_pass)} · Yeni talep · ${show(x.change_pass)}
    · Gerileme · ${x.regressions?.length ?? "—"} · Yerel puan · ${x.local_points ?? "—"}/8,5</small>
    <small>Hazırlık dahil ilk teslim · ${n(x.initial_seconds)} sn · Değişiklik · ${x.change_seconds == null ? "—" : n(x.change_seconds) + " sn"}</small></div>`).join("")}
  </details>`
}

function flow() {
  const p = project.plan,
    s = project.state,
    c = project.costs,
    j = project.job
  if (!s) return hint(project.error, "danger")
  const a = s.action,
    key = s.phase,
    stage = s.phases[key],
    isMain = key === "main"
  const index = studyStep(s)
  const needsCosts = s.needs_costs
  const action = needsCosts
    ? link("study/" + id + "/costs", "Maliyet bilgilerini tamamla", "button primary")
    : a === "review"
      ? link("study/" + id + "/review", "Kararları aç", "button primary")
      : a === "done"
        ? link("study/" + id + "/reliability", "Nihai sonucu incele", "button primary")
        : a === "drift" || a === "anchor_review"
          ? link("revise/" + id, "Yeni sürüm", "button primary")
          : btn(project.external ? "Terminal komutunu al" : names[a], a === "human" ? "human" : "start", a, "primary")
  const tools = [
    project.terminal_key && btn("Tamamlandı · Son kaydı oku", "terminal-log", project.terminal_key),
    needsCosts && a === "smoke" && btn(names.smoke, "start", a),
    (index === 5 || a === "freeze") && link("study/" + id + "/providers", "Sağlayıcıları kontrol et"),
    !needsCosts && (index === 5 || a === "freeze") && link("study/" + id + "/costs", "Maliyet ve kota"),
    link("study/" + id + "/plan", "Planı incele"),
  ].filter(Boolean).join("")
  const job = j?.running
    ? hint(
        (j.id === id ? "" : "Başka bir araştırmada ") +
          names[j.action] +
          " · İşlem sürüyor. Sayfayı kapatsan da yerel hizmeti açık tut.",
      )
    : j?.id === id
      ? hint(
          names[j.action] + (j.ok ? " · İşlem tamamlandı." : " · " + j.message),
          j.ok ? "soft" : "danger",
        )
      : ""
  return `<div class="grid"><div class="stack"><section class="card"><div class="row"><div class="over">${index} / 8 · ${wizardSteps[index - 1][0]}</div>${pill(stage.runs + " / " + c[key] + " koşu kaydı")}</div>
 <h2 style="margin-top:10px">${needsCosts ? "Maliyet ve kota ayarları" : a === "done" ? "Rapor hazır" : names[a]}</h2><p>${needsCosts ? "Abonelikle çalışacaksan oturum seçeneğini işaretle. Kullanıma göre ödeme yapacaksan model fiyatlarını ve kullanım tahminini gir." : desc[a]}</p>
 ${freezeNote(s)}
 ${usageNote(s)}
 ${executionNote(s)}
 ${project.external ? hint("Koşuyu kendi terminalinde başlat. Studio komutu hazırlar ve tamamlandığında kayıtları doğrular.") : ""}
 ${functionalSummary(s)}
 ${anchorDetails(s.anchor_check)}
 ${isMain && a === "freeze" ? hint("Soru onayları tamam. Sabitlemeden önce planlayıcıdan yeterliliği ayrıca kontrol et.", "warn") : ""}
 ${s.paid && s.balance ? hint(spendNote(s.balance), s.balance.cap == null || s.balance.unknown ? "warn" : "soft") : ""}
 ${job}<div class="actions">${j?.running ? "" : action + tools}</div></section>
 ${a === "done" ? reports(true) : ""}
 </div><aside class="stack"><section class="card"><h2>Araştırma adımları</h2>${progress(index, a === "done")}</section>
 <details class="card"><summary>Plan sınırları ve maliyet</summary>${budgets(c, p)}<p>${link("study/" + id + "/costs", "Maliyeti hesapla ve sınır belirle →")}</p></details>
 <section class="card"><h2>İlerleme</h2>${["pilot", "main"]
   .map((k) => {
     const r = s.phases[k]
     return `<div id="progress-${k}"><p><b>${phase(k)}</b> · ${r.runs} / ${c[k]}</p><small>${r.grade} test · ${r.trace} iz · ${project.plan.judge ? r.judge + " Jev görüşü" : "Jev kapalı"} · ${r.errors} altyapı hatası</small><small>${statusLabels(r)}</small>${quotaNote(r)}</div>`
   })
   .join(
     "",
   )}<p class="compact muted">Kayıt sayıları başarı oranı göstermez.</p></section></aside></div>`
}
function setup() {
  const p = project.plan
  return `<div class="grid"><div class="stack"><section class="card"><h2>Araştırma sorusu</h2><p>${e(p.hypothesis)}</p><p class="muted">${e(p.primary)}</p></section>${p.task_ids.map((t) => `<section class="card"><h2>${e(t)}</h2><p class="reading">${e(project.prompts[t]["prompt.md"])}</p>${p.arms.some((a) => a.method === "sdd") ? hint(project.prompts[t]["change.md"]) : ""}</section>`).join("")}</div><div class="stack"><section class="card"><h2>Yöntemler ve profiller</h2>${p.arms.map((a) => `<p><b>${e(a.id)}</b> · ${e(a.description)}</p><small>${e(a.instruction)}</small>`).join("")}<hr>${p.profiles.map((m) => `<p>${e(m.id)}</p><small>${e(m.provider + " · " + m.effort)}</small>`).join("")}</section><section class="card"><h2>Belgeler</h2><div class="files">${["PROTOCOL.md", "specs/plan.yaml", ...(project.sources ? ["SOURCES.md"] : []), "README.md"].map((k) => btn(k, "file", k)).join("")}</div></section></div></div>`
}
function review() {
  const s = project.state,
    r = s?.review
  if (!r)
    return hint(
      project.error ||
        "Pilot tamamlanıp kalibrasyon raporu doğrulandığında her soru için öneri ve karar alanı açılacak.",
    )
  const next = Object.keys(r.tasks).find(k => !r.latest[k])
  return `<div class="stack"><div class="card"><h2>6 / 8 · Kalibrasyon</h2><p>Her soru için gerekçeni kaydet. Son karar geçerlidir. Yeni sorular ve değişiklikler yeni bir sürümde yeniden sınanır.</p><div class="actions">${link("study/" + id + "/reliability", "Karar için yeterliliği incele") + link("study/" + id + "/plan", "Planlayıcı")}${link("revise/" + id, "Yeni sürüm hazırla", !next && !s.approved ? "button primary" : "button")}</div></div>
 ${Object.values(r.tasks)
   .map((t) => {
     const options = Object.keys(decisions).filter((k) =>
       k === "approve"
         ? !t.review_required
         : k === "exception"
           ? t.review_required &&
             !t.holds.length &&
             !["coverage", "execution", "measurement", "sample", "pilot"].includes(t.action)
           : true,
     )
     return `<section class="card fields">${taskCard(t)}${pill(decisions[r.latest[t.task]] || "Karar bekliyor")}
 ${s.phases.main.frozen ? "" : `<form class="fields decision" data-task="${e(t.task)}"><div class="two"><label>Karar<select required name="decision"><option value="">Seç</option>${options.map((k) => `<option value="${k}">${decisions[k]}</option>`).join("")}</select></label><label>İnceleyen<input required name="reviewer"></label></div><label>Gerekçe<textarea required name="reason"></textarea></label><button class="${next === t.task ? "primary" : ""}">Kararı kaydet</button></form>`}
 ${r.decisions
   .filter((x) => x.task === t.task)
   .map(
     (x) => `<small>${e(x.reviewer)} · ${decisions[x.action]} · ${e(x.reason)} · ${e(x.utc)}</small>`,
   )
   .join("")}</section>`
   })
   .join("")}</div>`
}
function reports(embedded = false) {
  if (project.error) return hint(project.error, "danger")
  return (
    link("study/" + id + "/panels", "Ek hakem paketi hazırla", "button section") +
    (embedded ? "" : link("study/" + id + "/reliability", "Güvenilirlik ve karar gerekçeleri →", "button section")) +
    `<div class="two">${["pilot", "main"]
      .map((k) => {
        const f = project.state?.phases[k].files || []
        return `<section class="card"><h2>${phase(k)}</h2><p>${k === "pilot" ? "Soru kalitesini ve tasarımı incele." : "Nihai sonuçlarda yalnız bu aşamayı kullan."}</p><div class="files">${f.map((v) => btn(v, "file", k + "/" + v)).join("") || hint("Henüz rapor yok.")}</div></section>`
      })
      .join("")}</div>` +
    hint(
      "Başarı ve süreyi birlikte yorumla. SDD çalışmasında gerilemeler için SDD.md dosyasını da incele.",
    )
  )
}
function confirmStep() {
  const s = project.state,
    p = project.plan
  const expected = "ONAY " + s.volume
  const agentRun = ["first", "run", "retry"].includes(s.action)
  modal(
    names[s.action],
    `<div class="fields"><b>${e(p.topic)} · v${p.revision} · ${phase(s.phase)}</b><p>${desc[s.action]}</p>
 ${s.paid && s.balance ? hint(spendNote(s.balance)) : ""}
 ${agentRun ? executionNote(s) : ""}
 ${freezeNote(s)}
 ${usageNote(s)}
 ${s.action === "freeze" ? executionNote(s) + hint(p.profiles.map(m => m.provider + " · " + m.id + " · " + m.effort).join(" / ")) +
   '<label><input type="checkbox" id="access-checked" required> Her model için hesabımda erişimi ve ücret koşullarını doğruladım. Studio yalnızca yerel kurulumu denetler.</label>' : ""}
 ${agentRun && s.execution?.subscription_only ? hint("Model API anahtarları engellenir. Studio sağlayıcının ek kredi kullanımını göremez. Claude ek kullanımı ve otomatik yüklemeler kapalı olmalı. ChatGPT’de mevcut kişisel krediler otomatik harcanabilir.", "warn") + '<label class="row"><input type="checkbox" id="credits-disabled" required>Seçili hesaplarda abonelik dışında kullanılabilecek kredi olmadığını doğruladım.</label>' : ""}
 ${project.external ? '<label class="row"><input type="checkbox" id="use-tmux"> tmux kullan</label><small>Varsayılan Bash. tmux ile terminalden ayrılsan da oturum sürebilir. Komutu yalnızca bir kez çalıştır.</small>' : ""}
 ${s.paid ? `<label>Devam etmek için “${expected}” yaz<input id="confirm" autocomplete="off"></label>` : hint("Bu adım ücretli servis çağrısı yapmaz.")}<div class="actions">${btn("Vazgeç", "close")}${btn(project.external ? "Komutu göster" : "İşlemi başlat", "launch", "", "primary")}</div></div>`,
  )
}
function showTerminal(data) {
  const shell = data.session ? "tmux" : "Bash"
  modal(shell + " komutu",
    `<div class="fields"><p>Komutu kendi terminaline yapıştır. İşlem bittiğinde bu pencereye dön.</p>
    <textarea id="terminal-command" readonly rows="6" spellcheck="false" aria-label="Terminal komutu">${e(data.command)}</textarea>
    ${data.session ? hint("Ayırmak için Ctrl+B, sonra D. Geri dönmek için tmux attach -t " + data.session) : ""}
    <small>Gizli anahtarlar komuta eklenmez. Gerekli hesap ve erişim ayarlarını terminalinde hazırla.</small>
    <div class="actions">${btn("Komutu kopyala","terminal-copy","","primary")}${btn("Tamamlandı · Kayıtları oku","terminal-log",data.key)}</div>
    <div role="status" id="terminal-message"></div></div>`)
}

async function showFile(v) {
  const [k, file] = v.split("/"),
    phase = ["pilot", "main"].includes(k) ? k : null,
    name = phase ? file : v
  const { text } = await api("file", { id, name, phase })
  modal(
    name,
    btn("Dosyayı indir", "download", "", "primary") +
      (name.endsWith(".md")
        ? `<div class="report">${renderText(text)}</div>`
        : `<pre>${e(text.slice(0, 50000))}</pre>`),
  )
  $("[data-do=download]").onclick = () => save(name.split("/").pop(), text)
}

const input = (label, k, v, help = "", type = "text", attrs = "required") =>
  `<label>${e(label)}<input type="${type}" name="${k}" value="${e(v)}" ${attrs}>${help ? "<small>" + e(help) + "</small>" : ""}</label>`
const number = (label, k, v, h = "") => input(label, k, v, h, "number", 'required min="1"')
const area = (label, k, v) =>
  `<label>${e(label)}<textarea name="${k}" required>${e(v)}</textarea></label>`
const select = (label, k, arr, v) =>
  `<label>${label}<select name="${k}">${arr.map(([key, s]) => `<option value="${e(key)}" ${key === v ? "selected" : ""}>${e(s)}</option>`).join("")}</select></label>`
const model = (m) => `<div class="choice fields model">${profileFields(m)}</div>`
const arm = (a) =>
  `<div class="choice fields arm"><div class="row"><b>Karşılaştırma kolu</b>${btn("Kaldır", "remove", "", "quiet")}</div><div class="two">${input("Kısa ad", "arm", a.id)}${select(
    "Yöntem",
    "method",
    [
      ["plain", "Doğal akış"],
      ["sdd", "Önce plan (SDD)"],
      ["verifier", "Açık doğrulayıcı"],
      ["instruction", "Özel talimat"],
    ],
    a.method,
  )}</div>${input("Açıklama", "description", a.description)}<div class="instruction" ${a.method === "instruction" ? "" : "hidden"}><label>Ajana ek talimat<textarea name="instruction">${e(a.instruction)}</textarea></label></div></div>`
function questions(pack) {
  const p = draft
  return Object.entries(library.catalog[pack] || {})
    .map(([k, v]) => {
      if (v.managed) return bankQuestion(k, v, p, pack)
      const init = pack === p.package,
        checked = init && p.task_ids.includes(k)
      return `<div class="choice question" data-key="${e(k)}"><label class="row"><input type="checkbox" name="include" ${checked ? "checked" : ""}>${e(k)}</label><div class="question-inputs" ${checked ? "" : "hidden"}><div class="fields"><label>İlk istek<textarea rows="5" name="question">${e(init ? (p.questions[k] ?? v.prompt) : v.prompt)}</textarea></label><div class="follow"><label>Yeni oturumdaki istek<textarea name="followup">${e(init ? (p.followups[k] ?? v.change) : v.change)}</textarea></label></div>${input("Kaynak vaka", "family", init ? p.design.families[k] || "" : "", "Aynı olaya dayanan sorulara aynı adı ver.", "text", "")}</div></div></div>`
    })
    .join("")
}
function editor(plan, revision, resume = false) {
  const missing = plan.task_ids.filter(k => !Object.hasOwn(library.catalog[plan.package] || {}, k))
  if (missing.length || !Object.hasOwn(library.catalog, plan.package))
    return head("Taslak", plan.topic, "Vaka paketi hazır değil.") +
      hint("Önce ilgili vakaları yerelde doğrula veya özgün görev paketini bağla. Seçimlerin korunuyor. " +
        [plan.package, ...missing].join(" · "), "warn") + link("cases", "Vaka bankasına git")
  draft = structuredClone(plan)
  draftStep = draft.wizard_step || 1
  delete draft.wizard_step
  if (revision) {
    draft.revision = Math.max(draft.revision, ...library.items.filter(x => x.name === draft.name).map(x => x.version)) + 1
    draft.version = 2
    draft.scoring = "requirements"
  }
  if (!resume || !plan.wizard_step) {
    if (!revision && !resume) draft.profiles = []
    if (draft.judge && !draft.scoring) draft.qualitative = true
    draft.judge = null
    delete draft.functional_pilot
    draft.max_judge_calls = 0
  }
  const p = draft
  const d = draft.design
  return (
    `<form id="editor" class="grid section" novalidate><div class="stack">
 <div id="step-title" tabindex="-1"></div>
 <section class="card fields" data-page="1">
 ${revision ? hint("Önceki sürümdeki sonuçlar ve kararlar korunacak.") : `<div class="shelf">Şablon seç ${btn("Önce plan (SDD)", "template", "sdd")}${btn("Açık doğrulayıcı", "template", "verifier")}</div>`}
 ${input("Konu", "topic", p.topic)}<div class="two">${input("Proje adı", "name", p.name, "Harf veya rakamla başla. İngilizce harf, rakam, alt çizgi veya tire kullan.", "text", 'required pattern="[a-zA-Z0-9][a-zA-Z0-9_\\-]*"')}${number("Sürüm", "revision", draft.revision)}</div>
 ${area("Neyi öğrenmek istiyorsun?", "hypothesis", p.hypothesis)}${area("Öncelikli başarı ölçütü", "primary", p.primary)}</section>
 <section class="card fields" data-page="2">${select(
   "Görev paketi",
   "package",
   Object.keys(library.catalog).map((k) => [
     k,
     k === "builtin"
       ? "Yerleşik örnekler"
       : k === "builtin-cases-en"
         ? "Yerleşik örnekler ve İngilizce vaka bankası"
       : k === "cases-tr"
         ? "Vaka bankası · Türkçe"
         : k === "cases-en"
           ? "Vaka bankası · İngilizce"
           : k,
   ]),
   p.package,
 )}
 ${!library.catalog["cases-tr"] && !library.catalog["cases-en"]
    ? hint("Vaka bankasında doğrulanmış vaka yok. Örneklerle devam edebilir veya taslağı kaydedip Vaka bankası’nda bir vaka hazırlayabilirsin.")
    : ""}
 <small>Örnekler sentetiktir. Bir soruyu değiştirirsen gizli testlerin yeni isteği ölçtüğünü kontrol et. Vaka bankasındaki doğrulanmış soruların dilini paket seçimiyle belirle. Metinleri değiştirmek için yeni vaka sürümü oluştur.</small>
 <div id="questions" class="fields">${questions(p.package)}</div></section>
 <section class="card fields" data-page="3"><h2>Yöntemler</h2>
 <small>İlk iki yöntemi karşılaştıracaksın. SDD için sırasıyla doğal akışı ve SDD’yi seç.</small>
 <div id="arms" class="fields">${p.arms.map(arm).join("")}</div>${btn("＋ Yöntem ekle", "arm")}
 <h2>Tekrarlar ve hedefler</h2>
 <small>Ana koşuda karar verebilmek için en az ${library.minimum_cases} bağımsız vaka gerekir. Aynı vakayı tekrarlamak bu sayıyı artırmaz.</small>
 ${select("Pilot kapsamı", "pilot_scope", [["standard","Standart · Her vaka ve profilde bir yöntem"], ["full","Tam kapsamlı · Tüm yöntemler"]],p.pilot_scope || "full")}
 <div class="two">${number("Pilot tekrarı", "pilot_repeats", p.pilot_repeats, "Bir tekrar teknik ön kontrol içindir. Tekrar tutarlılığını ölçmez.")}${number("Ana tekrar", "main_repeats", p.main_repeats, "Her vaka, yöntem ve profil için deneme sayısı")}</div>
 <div class="follow">${input("Anlamlı süre farkı (saniye)", "minimum_seconds", d.minimum_seconds, "Hangi zaman kazancı kararını değiştirir?", "number", 'min="0.001" step="any"')}</div>
 <details class="follow choice"><summary>Belgelenmiş toplam süre sınırı · isteğe bağlı</summary>
 <p>Yalnızca her iki yöntemde hazırlık ve değişiklik dahil tüm koşunun süresini kesin olarak sınırlayan, deneyden bağımsız bir dayanak varsa gir. Çağrı zaman aşımı ve pilotta görülen en yüksek süre yeterli değildir. Emin değilsen boş bırak.</p>
 <div class="fields">${input("Koşu başına kesin sınır (sn)", "total_cap", d.runtime_bound?.seconds, "Tek bir aşım kararı durdurur. Süreler kırpılmaz.", "number", 'min="0.001" step="any"')}${input("Sınırı garanti eden dayanak", "cap_source", d.runtime_bound?.evidence, "Kaynağı ve her iki yöntemde sınırın nasıl sağlandığını yaz. Sistem belgenin doğruluğunu denetleyemez.", "text", 'maxlength="2000"')}</div></details>
 <div class="follow"><div class="fields choice"><h3>Kaliteyi koruma sınırları</h3>
 <small>Hızı değerlendirirken ne kadar kaybı kabul edebilirsin? Ana sonuçları görmeden önce belirle. Boş alanlar için fayda veya eşdeğerlik kararı verilmez.</small>
 <div class="two">${input("En çok tam başarı kaybı", "max_success_loss_pp", d.max_success_loss_pp, "Yüzde puan. Başarının %90’dan %88’e düşmesi 2 puan kayıptır.", "number", 'min="0" max="99.999" step="any"')}
 ${input("En çok gerileme artışı", "max_regression_increase_pp", d.max_regression_increase_pp, "Yüzde puan. Gerilemenin %3’ten %4’e çıkması 1 puan artıştır.", "number", 'min="0" max="99.999" step="any"')}</div></div></div>
 <div class="two"><div id="gain">${input("Başarı farkı (yüzde puan)", "minimum_gain_pp", p.minimum_gain_pp, "SDD dışındaki araştırmalarda kullanılır. %60’tan %70’e artış 10 puandır.", "number", 'required min="0" max="99.99" step="any"')}</div>${input("Hedef güç (%)", "power", d.power * 100, "Önemli fark varsa onu saptama olasılığı", "number", 'required min="50" max="99" step="any"')}</div>
 <details><summary>İleri ayarlar</summary><div class="fields section"><div class="two">${input("Yanlış alarm sınırı (%)", "alpha", d.alpha * 100, "", "number", 'required min="0.1" max="10" step="any"')}${number("Aramadaki en çok tekrar", "max_repeats", d.max_repeats)}${number("Çağrı süresi (sn)", "timeout_seconds", p.timeout_seconds)}${number("Çağrı başına tur", "max_turns", p.max_turns)}</div>${input("Sıralama tohumu", "seed", p.seed, "", "number")}</div></details>
 <h2>Plan sınırları</h2><div class="two">${number("Koşu sınırı", "max_runs", p.max_runs, "Pilot ve ana koşu için toplam deneme hakkı")}</div>
 <small>Sınırlar otomatik artırılmaz.</small></section>
 <section class="card fields" data-page="4"><h2>Ajan modelleri</h2>
 <small>Model seçmeden taslak hazırlayabilirsin. Pilot için en az bir profil gerekli.</small>
 <div id="models" class="fields">${p.profiles.map(model).join("")}</div>${btn("＋ Profil ekle", "model")}
 <h2>Değerlendirme ve hakem</h2>
 <small>Başarı kararını etkileyen seçimler burada yapılır. Bağımsız hızlı, detaylı, A/B ve harici yapay zekâ incelemeleri için notlandırma sonrası Araçlar ve kayıtlar → Ek hakem bölümünü aç.</small>
 ${select("Değerlendirme", "assessment", [
   ["local", "Yalnız yerel kontroller"], ["human", "Yerel kontroller ve insan incelemesi"],
   ...(p.scoring ? [["jev", "Yerel kontroller ve Jev"], ["both", "Yerel kontroller, Jev ve insan incelemesi"]]
                 : [["jev", "İnsan incelemesi ve Jev desteği"]])
 ], p.judge ? (p.scoring && p.qualitative ? "both" : "jev") : p.qualitative ? "human" : "local")}
 <small>${p.scoring ? "Her gereksinim bir kez puanlanır. Jev açıkken yerel gereksinimler 8,5 ve Jev 1,5 puan getirir. Jev kapalıyken 10 puan yerel gereksinimlere dağılır." : "Her test bir kez sayılır. Jev yalnızca görüş verir."} Üç zorunlu kontrol ve 7/10 gerekir. Seçersen nitel insan incelemesi de geçme koşuludur.</small>
 <div id="functional-pilot" hidden>
  <label><input type="checkbox" name="functional_pilot" ${p.functional_pilot ? "checked" : ""}> İşlevsel SDD pilotunu Jev kalibrasyonundan önce ölç</label>
  <small>Yerel testler davranışları ölçer. Jev için ayrı kod kalitesi ölçütleri seç. Hakem kalibrasyonu geçmeden toplam puan ve ana koşu açılmaz.</small>
 </div>
 <div id="judge-cap">${input("Jev istek sınırı", "max_judge_calls", p.max_judge_calls, "Kontrol örnekleri ve görüşler için toplam sınır", "number", 'min="0" required')}</div>
 <small>Jev’i açmak dışarıya veri göndermez. Her ücretli işlem için ayrı onay gerekir.</small></section>
 <section class="card fields" data-page="5"><h2>Pilot hazırlığı</h2><div id="summary"></div>
 <small>${browserMode ? "Taslağı kaydet ve yerel Studio’da doğrulama, erişim kontrolü ve sabitlemeye devam et." : "Çalışmayı oluşturduktan sonra yerel doğrulama, erişim kontrolü ve sabitleme yapılır. Pilot ayrıca onay ister."}</small>
 <details id="options"><summary>Bütçe seçenekleri</summary>${btn("Bütçeleri karşılaştır", "budget-draft")}</details></section>
 <div class="actions">${btn("← Geri", "back")}${btn("Taslağı kaydet", "save-plan")}
 <button class="primary" id="next"></button></div></div>
 <aside class="stack"><section class="card" id="estimate"></section>
 <section class="card" id="steps"></section></aside></form>`
  )
}
function collect() {
  const p = structuredClone(draft),
    f = new FormData($("#editor"))
  for (const key of ["topic", "name", "hypothesis", "primary", "package", "pilot_scope"])
    p[key] = f.get(key)
  for (const key of [
    "revision",
    "pilot_repeats",
    "main_repeats",
    "max_runs",
    "max_judge_calls",
    "timeout_seconds",
    "max_turns",
    "seed",
    "minimum_gain_pp",
  ])
    p[key] = Number(f.get(key))
  p.judge = ["jev", "both"].includes(f.get("assessment")) ? "jev-1.14.0" : null
  p.qualitative = ["human", "both"].includes(f.get("assessment")) || (!p.scoring && !!p.judge)
  if (!p.judge) p.max_judge_calls = 0
  const field = (el, k) => el.querySelector('[name="' + k + '"]').value.trim()
  p.arms = $$(".arm").map((el) => {
    const method = field(el, "method")
    el.querySelector(".instruction").hidden = method !== "instruction"
    return {
      id: field(el, "arm"),
      description: field(el, "description"),
      method,
      instruction: method === "instruction" ? field(el, "instruction") : "",
    }
  })
  const sdd = p.arms.some((x) => x.method === "sdd")
  const canSeparate = Boolean(p.scoring && p.judge && sdd)
  $("#functional-pilot").hidden = !canSeparate
  if (canSeparate && f.has("functional_pilot")) p.functional_pilot = true
  else delete p.functional_pilot
  $$(".follow").forEach((x) => (x.hidden = !sdd))
  $("#gain").hidden = sdd
  p.profiles = $$(".model").map((el) => ({
    provider: field(el, "provider"),
    id: field(el, "model"),
    effort: field(el, "effort"),
  }))
  p.task_ids = []
  p.questions = {}
  p.followups = {}
  p.design = {
    runtime_bound:
      sdd && (f.get("total_cap") || f.get("cap_source")?.trim())
        ? { seconds: Number(f.get("total_cap")), evidence: f.get("cap_source")?.trim() }
        : null,
    max_success_loss_pp:
      sdd && f.get("max_success_loss_pp") ? Number(f.get("max_success_loss_pp")) : null,
    max_regression_increase_pp:
      sdd && f.get("max_regression_increase_pp") ? Number(f.get("max_regression_increase_pp")) : null,
    minimum_seconds: sdd && f.get("minimum_seconds") ? Number(f.get("minimum_seconds")) : null,
    power: Number(f.get("power")) / 100,
    alpha: Number(f.get("alpha")) / 100,
    max_repeats: Number(f.get("max_repeats")),
    families: {},
  }
  for (const el of $$(".question")) {
    const k = el.dataset.key,
      chosen = el.querySelector("input").checked
    el.querySelector(".question-inputs").hidden = !chosen
    if (!chosen) continue
    p.task_ids.push(k)
    const src = library.catalog[p.package][k]
    if (src.managed) {
      p.design.families[k] = src.family
      continue
    }
    if (field(el, "question") !== src.prompt) p.questions[k] = field(el, "question")
    if (sdd && field(el, "followup") !== src.change) p.followups[k] = field(el, "followup")
    if (field(el, "family")) p.design.families[k] = field(el, "family")
  }
  return p
}
function showDraft(step = draftStep) {
  if (!$("#editor")) return
  draftStep = step
  $$("[data-page]").forEach(el => el.hidden = Number(el.dataset.page) !== step)
  const [title, sub] = wizardSteps[step - 1]
  $("#step-title").innerHTML = head("Taslak · " + step + " / 8", title, sub)
  $("#steps").innerHTML = progress(step, false, !$(".model"))
  $('#editor [data-do="back"]').hidden = step === 1
  estimate()
  $("#step-title").focus()
  window.scrollTo(0, 0)
}

function advance() {
  const p = collect()
  const runs = pilotVolume(p) + p.profiles.length * p.task_ids.length * p.arms.length * p.main_repeats
  const issues = [
    library.items.some(x => x.name === p.name && x.version === p.revision) &&
      "Bu ad ve sürüm kayıtlı. Yeni bir sürüm numarası seç.",
    !p.task_ids.length && "En az bir vaka seç.",
    p.arms.length < 2 ? "Karşılaştırmak için iki yöntem ekle."
      : runs > p.max_runs && "Koşu sınırı aşılıyor. Tekrarları veya sınırı gözden geçir.",
    p.judge && p.profiles.length && p.max_judge_calls < 2 * runs + 8 * p.task_ids.length &&
      "Jev istek sınırı planın altında. Sınırı veya planı gözden geçir.",
  ]
  for (let i = 1; i <= Math.min(draftStep, 4); i++) {
    const field = $$(`[data-page="${i}"] input, [data-page="${i}"] textarea`).find(el => !el.checkValidity())
    if (field || issues[i - 1]) {
      showDraft(i)
      if (field) {
        if (field.closest("details")) field.closest("details").open = true
        field.reportValidity()
      } else notify(issues[i - 1])
      return false
    }
  }
  if (draftStep < 5) showDraft(draftStep + 1)
  else if (!p.profiles.length && !browserMode) showDraft(4)
  else return true
  return false
}

function estimate() {
  const p = collect(),
    q = p.task_ids.length,
    count = q * p.arms.length * p.profiles.length
  const pilot = pilotVolume(p),
    main = count * p.main_repeats,
    runs = pilot + main
  $("#judge-cap").hidden = !p.judge
  $("#judge-cap input").disabled = !p.judge
  $("#next").textContent = draftStep === 5
    ? p.profiles.length ? "Çalışmayı oluştur →" : "Model seç →"
    : "Devam → " + wizardSteps[draftStep][0]
  if (browserMode && draftStep === 5) $("#next").textContent = "Kaydet ve yerel Studio’ya aktar →"
  $("#options").hidden = !count
  const warnings = [
    q < library.minimum_cases && "Bu planla akışı deneyebilirsin. Nihai karar için en az " + library.minimum_cases + " bağımsız vaka gerekiyor.",
    p.pilot_repeats === 1 && "Pilot teknik ön kontroldür. Tekrar tutarlılığı ölçülmez.",
  ].filter(Boolean).map(t => hint(t, "warn")).join("")
  $("#summary").innerHTML = `<p><b>${e(p.topic)}</b> · v${p.revision}</p>
    <p>${e(p.primary)}</p><p>${e(p.task_ids.join(", "))} · ${e(p.arms.map(a => a.description).join(" / "))}</p>
    <p>${e(p.profiles.map(m => m.provider + " · " + m.id + " · " + m.effort).join(", "))}</p>
    <p>Yerel kontroller${p.qualitative ? " · İnsan incelemesi" : ""}${p.judge ? (p.scoring ? " · Jev 1,5/10" : " · Jev desteği") : ""}${p.functional_pilot ? " · Önce işlevsel pilot" : ""}</p>` +
    warnings + (!p.profiles.length ? hint("Pilot için model gerekli. Taslağı şimdi kaydedebilirsin.", "warn") : "")
  $("#estimate").hidden = draftStep < 3
  $("#estimate").innerHTML =
    `<div class="over">Canlı önizleme</div><div class="metrics"><div><b>${q}</b><small>Soru</small></div><div><b>${p.arms.length}</b><small>Yöntem</small></div><div><b>${p.profiles.length}</b><small>Profil</small></div></div><hr>` +
    (count && p.arms.length > 1
      ? budgets({ pilot, main, runs, judge_calls: p.judge ? 2 * runs + 8 * q : 0 }, p)
      : hint("Koşu sayısı ve maliyet henüz hesaplanamıyor. Model seçmeden taslağı kaydedebilirsin.") +
        (!p.judge ? hint("Jev kapalı · 0 istek · $0 · Hakem kalibrasyonu uygulanmıyor.") : ""))
}

function guide() {
  return (
    head("Rehber", "Araştırma adımları") +
    (browserMode ? `<section class="card stack section"><h2>Yerel Studio’ya aktar</h2><p>Tarayıcıdaki taslakları ve vakaları Ayarlar → Yedeği indir ile kaydet. Python 3.12+ ve uv ile motoru kur, ardından şu komutları çalıştır.</p><pre>git clone https://github.com/criterialoop/criterialoop.git
cd criterialoop
uv sync --locked --extra design
.venv/bin/criterialoop studio --workspace "$HOME/eval-studies" --open</pre><p>Yerel Studio’da Ayarlar → Yedekten geri yükle ile dosyayı seç ve Geçmiş’ten taslağını aç. Vaka doğrulaması ve pilot yerelde yapılır.</p>${link("settings", "Yedekleme ayarları")}</section>` : "") +
    `<div class="grid section"><section class="card stack">${wizardSteps
      .map(([t, d], i) => `<div class="lines"><h3>${i + 1} · ${t}</h3><p>${d}</p></div>`)
      .join(
        "",
      )}</section><aside class="card"><h2>Örnek hesap</h2><p>2 vaka, 2 yöntem ve 2 profilde tek tekrarlı standart pilot 4, tam kapsamlı pilot 8 koşu yapar. Dört ana tekrar ayrıca 32 koşudur.</p><p>Jev varsayılan olarak kapalıdır. Açarsan her çözüm için iki kez görüş verir. İki soru için ayrıca 16 kontrol isteği gerekir. Tam kapsamlı pilot ve ana koşuyla toplam 96 istek.</p>${hint("Planlayıcının örnek sekmesindeki 1.800 ve 4.200 sayıları yalnız örnek üst sınırlar. Hesabına ait bir kota göstermez.")}</aside></div>`
  )
}
async function route() {
  const g = ++generation
  clearTimeout(poll)
  if (blob) {
    URL.revokeObjectURL(blob)
    blob = null
  }
  if (dlg.open) dlg.close()
  const [page = "home", key, tab = "flow"] = (location.hash.slice(1) || "home").split("/")
  $('header [href="#new"]').classList.toggle("primary", page === "home")
  $$("nav a").forEach((a) =>
    a.classList.toggle(
      "active",
      a.hash ===
        "#" +
          (["archive", "history", "snapshot", "copy"].includes(page)
            ? "history"
            : page === "simulation"
              ? "validation"
              : ["validation", "help", "settings"].includes(page)
                ? page
                : ["cases", "case"].includes(page)
                  ? "cases"
                  : "home"),
    ),
  )
  try {
    if (page === "budget") {
      const lib = await api("list")
      if (g !== generation) return
      const items = lib.items.filter((x) => !x.error)
      app.innerHTML =
        head(
          "Araştırma tasarımı · V3",
          "Koşu bütçesi",
          "Örnek senaryo · İki yöntemin başarı oranını karşılaştır. Buradaki sayılar gerçek hesap kotanı göstermez.",
        ) +
        `<div class="shelf val-tabs">${link("home", "← Araştırmalar")}${items.map((x) => link("study/" + x.id + "/budget", x.title + " · v" + x.version)).join("")}</div><div id="budget"></div>`
      await budgetView($("#budget"), {})
      window.scrollTo(0, 0)
      return
    }
    if (page === "validation") {
      const data = await api("validation")
      if (g === generation) validationView(data, key, tab)
      return
    }
    if (page === "simulation") {
      const [first, second] = await Promise.all([
        api("simulation"),
        api("simulation", { replication: true }),
      ])
      if (g === generation) simulationView(first, second, key, tab === "check")
      return
    }
    const lib = await api("list")
    if (g !== generation) return
    library = lib
    let body = "",
      after = () => {}
    id = key
    if (page === "cases" || page === "case") {
      await showBank(page, key, tab, g)
      return
    }
    if (page === "history") body = historyPage(await api("history"))
    else if (page === "settings") {
      body = settingsPage()
      after = bindBackup
    } else if (page === "snapshot" || page === "copy") {
      const record = await api("snapshot", {id: key})
      if (g !== generation) return
      if (page === "snapshot") body = snapshotPage(record, key)
      else {
        body = editor(record.plan, true)
        after = () => showDraft()
      }
    } else if (page === "archive") {
      const ar = await api("archive", { id })
      if (g !== generation) return
      archive = ar
      body = archivePage()
      after = () => (Object.keys(ar.docs).length ? archived(Object.keys(ar.docs)[0]) : rounds())
    } else if (page === "help") body = guide()
    else if (page === "draft") {
      body = editor(lib.drafts[key.startsWith("plan-") ? lib.draft_ids.indexOf(key) : Number(key)], false, true)
      after = () => showDraft()
    } else if (page === "new") {
      const plan = key ? bankPlan(key, tab, lib) : lib.templates.sdd
      body = editor(plan, false)
      after = () => showDraft()
    } else {
      const homePage = !["study", "revise"].includes(page)
      if (homePage) id = lib.items.filter((x) => !x.error).at(-1)?.id
      const detail = id ? await api("detail", { id }) : null
      if (g !== generation) return
      project = detail
      if (homePage) body = home()
      else if (page === "revise") {
        body = editor(project.plan, true)
        after = () => showDraft()
      } else {
        body = studyHeader(tab)
        if (tab === "panels") {
          body += panelOptions(project.plan)
          const key = id
          after = () => bindPanel(key)
        } else if (tab === "providers") {
          body += '<section id="providers" class="stack"></section>'
          const key = id
          after = () => providersView($("#providers"), key)
        } else if (tab === "costs") {
          body += '<section id="costs" class="stack"></section>'
          const key = id
          after = () => costsView($("#costs"), key, project.plan)
        } else if (tab === "budget") {
          body += '<div id="budget"></div>'
          const key = id
          after = () => budgetView($("#budget"), { id: key })
        } else if (tab === "reliability") {
          body += '<section id="reliability"></section>'
          after = () => reliabilityView(id, project, g)
        } else if (tab === "plan") {
          body +=
            `<section class="card"><div class="row"><h3>Soru, model ve tekrar seçimi</h3>${link("study/" + id + "/budget", "V3 ile bütçeyi karşılaştır →", "button primary")}</div><p>Aşağıdaki klasik güç hesabı eşleştirilmiş t testine dayanır. V3’ün nihai karar olasılığını vermez.</p></section>` +
            '<div id="loading">Senaryolar hesaplanıyor…</div><iframe hidden sandbox="allow-scripts allow-downloads" title="Araştırma planlayıcısı"></iframe>'
          after = async () => {
            try {
              const r = await api("design", { id })
              if (g !== generation) return
              blob = URL.createObjectURL(new Blob([r.html], { type: "text/html" }))
              $("iframe").src = blob
              $("iframe").hidden = false
              $("#loading").remove()
            } catch (err) {
              if (g === generation) $("#loading").textContent = err.message
            }
          }
        } else body += ({ flow, setup, review, reports }[tab] || flow)()
      }
    }
    if (g !== generation) return
    app.innerHTML = body
    after()
    window.scrollTo(0, 0)
    if (lib.job?.running && page === "study" && tab === "flow") watch(g)
  } catch (err) {
    if (g === generation)
      app.innerHTML = hint(err.message, "danger") + link("home", "Çalışmalara dön")
  }
}
function statusLabels(r) {
  const labels = {
    completed: "tamamlandı",
    timeout: "süre doldu",
    budget_exhausted: "tur sınırı",
    infra_error: "altyapı hatası",
  }
  return Object.entries(r.statuses)
    .map(([k, v]) => n(v) + " " + (labels[k] || "diğer"))
    .join(" · ")
}
function watch(g) {
  poll = setTimeout(async () => {
    try {
      const j = await api("job")
      if (g !== generation) return
      if (j.running) {
        if (j.id === id) {
          const stages = await api("progress", { id })
          if (g !== generation) return
          for (const [key, r] of Object.entries(stages)) {
            $("#progress-" + key).innerHTML =
              `<p><b>${phase(key)}</b> · ${r.runs} / ${project.costs[key]}</p><small>${r.grade} test · ${r.trace} iz · ${project.plan.judge ? r.judge + " Jev görüşü" : "Jev kapalı"}</small><small>${statusLabels(r)}</small>${quotaNote(r)}`
          }
        }
        watch(g)
      } else route()
    } catch (err) {
      notify(err.message)
    }
  }, 3000)
}
document.addEventListener("click", async (event) => {
  const b = event.target.closest("button[data-do]")
  if (!b) return
  const { do: action, v } = b.dataset
  b.disabled = true
  try {
    switch (action) {
      case "close":
        dlg.close()
        break
      case "budget-draft":
        modal("Taslak bütçesini karşılaştır", '<div id="draft-budget"></div>')
        await budgetView($("#draft-budget"), { draft: collect() })
        break
      case "refresh":
        await route()
        break
      case "archive-file":
        archived(v)
        break
      case "export-archive":
        save(v, archive.docs[v])
        break
      case "rounds":
        rounds()
        break
      case "file":
        await showFile(v)
        break
      case "back":
        showDraft(draftStep - 1)
        break
      case "save-plan":
        await api("save-plan", {plan: collect(), step: draftStep})
        notify("Taslak çalışma alanına kaydedildi. Ana sayfadan devam edebilirsin.")
        break
      case "human": {
        const {cards} = await api("human", {id, revision_key: project.state.revision_key})
        modal("Nitel insan incelemesi", cards.map(c =>
          `<section class="card"><h3>${e(c.task_id)} · ${e(c.blind_code)}</h3><pre>${e(c.evidence)}</pre>
           ${c.items.map(it => `<div data-criterion="${e(it.key)}">
             <p>${e(it.question)}</p><pre>${e(it.scope)}</pre>
             ${select("Kararın", "decision", [["", "Seç"],["pass", "Geçti"],["fail","Kaldı"]], "")}
             ${area("Gerekçe", "note", "")}</div>`).join("")}</section>`
        ).join("") + btn("Kararları kaydet", "save-human", "", "primary"))
        break
      }
      case "save-human": {
        const decisions = {}
        for (const el of $$("[data-criterion]")) {
          const decision = el.querySelector("select").value, note = el.querySelector("textarea").value.trim()
          if (!decision || !note) {
            el.scrollIntoView()
            notify("Her ölçüt için karar ve gerekçe yaz.")
            return
          }
          decisions[el.dataset.criterion] = {decision, note}
        }
        await api("human", {id, revision_key: project.state.revision_key, decisions})
        dlg.close()
        await route()
        break
      }
      case "start":
        confirmStep()
        break
      case "launch": {
        const s = project.state
        if (s.paid && $("#confirm").value !== "ONAY " + s.volume) {
          $("#confirm").setCustomValidity("Onay metnini gösterildiği gibi yaz.")
          $("#confirm").reportValidity()
          break
        }
        const access = $("#access-checked")
        if (access && !access.reportValidity()) break
        const credits = $("#credits-disabled")
        if (credits && !credits.reportValidity()) break
        const reply = await api(project.external ? "terminal-command" : "start", {
          tmux: $("#use-tmux")?.checked,
          access_checked: access?.checked,
          credits_disabled: credits?.checked,
          id,
          action: s.action,
          revision_key: s.revision_key,
          confirm: $("#confirm")?.value,
        })
        dlg.close()
        if (project.external) showTerminal(reply)
        else await route()
        break
      }
      case "terminal-copy": {
        const field = $("#terminal-command")
        field.select()
        try {
          await navigator.clipboard.writeText(field.value)
          $("#terminal-message").textContent = "Komut kopyalandı."
        } catch {
          $("#terminal-message").textContent = "Seçili komutu klavyeyle kopyalayabilirsin."
        }
        break
      }
      case "terminal-log": {
        try {
          const result = await api("terminal-log", { id, key:v })
          dlg.close()
          await route()
          modal(result.ok ? "Kayıtlar doğrulandı" : "İşlem inceleme bekliyor",
            hint(result.message, result.ok ? "soft" : "warn") +
            `<p>${e(phase(result.phase))} · ${e(names[result.action])} · Çıkış kodu ${e(result.exit)}</p><small>${e(result.ended)}</small>` +
            btn("Kapat","close"))
        } catch (err) {
          const message = $("#terminal-message")
          if (dlg.open && message) message.textContent = err.message
          else notify(err.message)
        }
        break
      }
      case "template":
        if (confirm("Formdaki seçimler bu şablonla değiştirilsin mi?")) {
          app.innerHTML = editor(library.templates[v], false)
          showDraft()
        }
        break
      case "arm":
        $("#arms").insertAdjacentHTML(
          "beforeend",
          arm({ id: String.fromCharCode(65 + $$(".arm").length), method: "instruction" }),
        )
        estimate()
        break
      case "model":
        $("#models").insertAdjacentHTML(
          "beforeend",
          model({ provider: library.providers[0], id: Object.keys(library.profiles[library.providers[0]].models)[0] }),
        )
        estimate()
        break
      case "remove":
        b.closest(".choice").remove()
        estimate()
        break
    }
  } catch (err) {
    dlg.close()
    notify(err.message)
  } finally {
    b.disabled = false
  }
})
document.addEventListener("input", (ev) => {
  if (ev.target.closest(".allocation")) return
  if (ev.target.id === "confirm") ev.target.setCustomValidity("")
  if (!ev.target.closest("#editor")) return
  updateProfile(ev.target)
  if (ev.target.name === "package") $("#questions").innerHTML = questions(ev.target.value)
  estimate()
})
document.addEventListener("submit", async (ev) => {
  ev.preventDefault()
  const f = ev.target,
    b = f.querySelector("button:not([type=button])")
  b.disabled = true
  try {
    if (f.id === "editor") {
      if (!advance()) return
      if (browserMode) {
        await api("save-plan", {plan: collect(), step: draftStep})
        modal("Taslak kaydedildi", `<p>Yedeğini indir ve yerel Studio’da pilot hazırlığına devam et.</p>${link("settings", "Yedeği indir", "button primary")}${link("help", "Aktarım adımları")}`)
        return
      }
      const { id: key } = await api("create", { plan: collect() })
      location.hash = "study/" + key
      notify("Araştırma kaydedildi. Henüz koşu başlatılmadı.")
    } else if (f.matches(".decision")) {
      const s = project.state
      const { pending } = await api("review", {
        id,
        task: f.dataset.task,
        token: s.review.token,
        revision_key: s.revision_key,
        ...Object.fromEntries(new FormData(f)),
      })
      if (!pending.length) location.hash = "study/" + id
      else await route()
      notify("Karar kaydedildi.")
    }
  } catch (err) {
    notify(err.message)
  } finally {
    b.disabled = false
  }
})
window.addEventListener("hashchange", route)
route()
