"use strict"
function bankPlan(key, lang, lib) {
  const pack = "cases-" + lang,
    task = lib.catalog[pack]?.[key]
  if (!task) throw Error("Bu dilde doğrulanmış bir sürüm bulunamadı.")
  const p = structuredClone(lib.templates[task.sdd ? "sdd" : "verifier"])
  p.package = pack
  p.task_ids = [key]
  p.name = key + "-" + lang
  return p
}
function bankQuestion(k, v, p, pack) {
  return `<div class="choice question" data-key="${e(k)}"><label class="row"><input type="checkbox" name="include" ${p.package === pack && p.task_ids.includes(k) ? "checked" : ""}>${e(v.title)}</label>
 <small>${e(k)} · ${v.sdd ? "SDD" : "Tek aşama"} · ${e(v.family)}</small>
 <div class="question-inputs" hidden><p class="reading">${e(v.prompt)}</p>${v.change ? hint(v.change) : ""}<small>Doğrulanmış soru · Bu sürümde metin ve kaynak ailesi sabittir.</small></div></div>`
}
const CaseUI = (() => {
  const tabs = [
    "Olay ve kaynaklar",
    "Soru ve başlangıç",
    "Testler",
    "Referans çözümler",
    "Jev kontrolleri",
    "Doğrulama",
  ]
  const names = ["Doğru çözüm", "Alternatif doğru çözüm", "Hatalı çözüm 1", "Hatalı çözüm 2"]
  const languages = { tr: "Türkçe", en: "İngilizce" }
  const gateNames = {
    G1: "G1 · Girdi ve çıktı sözleşmesi",
    G2: "G2 · Kritik doğruluk",
    G3: "G3 · Güvenlik ve veri bütünlüğü",
  }
  const scopes = { public: "Açık örnek", hidden: "Gizli test", change: "Yeni istek · Gizli" }
  let data,
    row,
    tab,
    dirty = false,
    busy = false,
    result = "",
    leads = [],
    items = []
  const test = (gate = "G1", scope = "hidden") => ({ id: "", gate, scope, sample: "", expected: "" })
  const source = () => ({ url: "", opened: "", title: "", note: "" })
  const criterion = () => ({
    id: "",
    question: "",
    passed: "",
    failed: "",
    labels: ["pass", "pass", "fail", "fail"],
  })
  const empty = () => ({
    title: "",
    slug: "",
    family: "",
    problem: "",
    adaptation: "",
    sources: [source()],
    sdd: false,
    tr: "",
    en: "",
    tr_change: "",
    en_change: "",
    starter: "",
    checks: [test("G1", "public"), test(), test("G2"), test("G3")],
    refs: ["", "", "", ""],
    failures: ["", ""],
    anchors: ["", "", "", ""],
    criteria: [],
  })
  const get = (k) => k.split(".").reduce((o, p) => o[p], data)
  const action = (label, k, cls = "") =>
    `<button type="button" class="${cls}" data-case="${e(k)}">${e(label)}</button>`
  const field = (k, label, rows = 0, help = "", type = "text") =>
    `<label>${e(label)}${rows ? `<textarea data-bind="${k}" rows="${rows}" class="${type === "code" ? "code" : ""}" spellcheck="${type !== "code"}">${e(get(k) ?? "")}</textarea>` : `<input data-bind="${k}" type="${type}" value="${e(get(k) ?? "")}">`}${help ? "<small>" + e(help) + "</small>" : ""}</label>`
  const choice = (k, label, opts) =>
    `<label>${label}<select data-bind="${k}">${Object.entries(opts)
      .map(
        ([v, t]) =>
          `<option value="${e(v)}" ${String(get(k)) === v ? "selected" : ""}>${e(t)}</option>`,
      )
      .join("")}</select></label>`
  const code = (k, label, rows = 10, help = "") => field(k, label, rows, help, "code")
  const remove = (k, i) => action("Kaldır", "remove:" + k + ":" + i, "quiet")
  const use = (r) =>
    r.languages
      .map((l) => link("new/" + r.id + "/" + l, languages[l] + " kullan", "button compact"))
      .join("")
  function bank() {
    return `<div class="row"><div>${head("Hazırlık", "Vaka bankası", "Gerçek olayları tekrarlanabilir görevlere dönüştür.")}</div>${link("case/new", "＋ Yeni vaka", "button primary")}</div>
  <div class="row section"><h2>Vaka sürümleri</h2>${pill(items.filter((x) => x.verified).length + " doğrulanmış")}</div>
  <div class="stack">${
    items.length
      ? items
          .map(
            (
              x,
            ) => `<section class="card row"><div><div class="over">${e(x.slug)} · v${x.version} · ${x.sdd ? "SDD" : "Tek aşama"}</div><h2>${e(x.title)}</h2><small>${x.sources} kaynak · ${x.checks} örnek ve test · ${x.languages.map((k) => languages[k]).join(" / ")}</small></div>
  <div class="actions">${x.verified ? use(x) : pill("Taslak")}${link("case/" + x.id, "Aç →")}</div></section>`,
          )
          .join("")
      : hint("Henüz kayıt yok. Boş bir vaka aç veya aşağıdaki örneklerden birini düzenle.")
  }</div>
  <h2 class="section">Örnekten başla</h2>
  <div class="two">${[
    ["dates", "CPython · Tarih ayrıştırma", "Hatalı tarih girdilerinin kabul edilmesi"],
    ["keys", "pandas · Tekilleştirme", "Sondaki NUL karakteriyle ayrışan kayıtlar"],
  ]
    .map(
      ([k, t, m]) =>
        `<section class="card"><div class="over">Sentetik uyarlama</div><h2>${t}</h2><p>${m}</p><div class="actions">${link("case/" + k + "/single", "Tek aşama")}${link("case/" + k + "/sdd", "SDD · İki aşama")}</div></section>`,
    )
    .join("")}</div>
  <details class="card section"><summary>Kaynak adayları · ${leads.length} hata bildirimi</summary>
  <p class="muted">Bu liste başlangıç taramasıdır. Her kaynağın görevle ilgisini ve gerçek etkisini değerlendir. Aday seçmek doğrulama anlamına gelmez.</p>
  ${leads.map((x) => `<div class="step"><div><b>${e(x.title)}</b><small>${e(x.opened)} · ${e(x.url.split("/")[3])} #${x.issue}</small></div><a target="_blank" rel="noopener noreferrer" href="${e(x.url)}">Kaynağı aç ↗</a>${link("case/lead/" + x.issue, "Taslak aç")}</div>`).join("")}</details>
  <p class="section muted">Kaynakları elle incele. Bağlantılar otomatik açılmaz. Doğrulama, hazırladığın kodu ve testleri sınar. Kaynağın doğruluğu ve çeviri eşdeğerliği araştırmacıya aittir.</p>`
  }
  function evidence() {
    return `<h2>Gerçek olaydan araştırma sorusuna</h2>
  ${field("title", "Vaka başlığı")}
  <div class="two">${field("slug", "Kısa ad", 0, "Örneğin tarih-aktarimi. Küçük Latin harfiyle başla.")}${field("family", "Vaka ailesi", 0, "Aynı olaydan türeyen görevlerde aynı adı kullan.")}</div>
  ${field("problem", "Ne oldu ve kimi etkiledi?", 3)}
  ${field("adaptation", "Hangi davranışı nasıl uyarladın?", 3, "Özgün olayla sentetik görevin farklarını ve başarı ölçütünü yaz.")}
  <h2>Kaynaklar</h2>
  ${data.sources
    .map(
      (
        s,
        i,
      ) => `<div class="choice fields"><div class="row"><b>Kaynak ${i + 1}</b>${remove("sources", i)}</div>
  ${field("sources." + i + ".title", "Başlık")}
  <div class="two">${field("sources." + i + ".url", "HTTPS bağlantısı", 0, "Herkese açık, erişim anahtarı içermeyen adres", "url")}
  ${field("sources." + i + ".opened", "Kaynak tarihi", 0, "Biliniyorsa", "date")}</div>
  ${/^https:\/\//i.test(s.url) ? `<a target="_blank" rel="noopener noreferrer" href="${e(s.url)}">Kaynağı aç ↗</a>` : ""}
  ${field("sources." + i + ".note", "Bu kaynak hangi iddiayı destekliyor?", 3)}
  </div>`,
    )
    .join("")}
  ${action("＋ Kaynak ekle", "add:sources")}`
  }
  function prompts() {
    return `<h2>Ajanın göreceği içerik</h2>
   ${choice("sdd", "Görev biçimi", { false: "Tek aşama · Örneğin Verifier", true: "İki aşama · SDD" })}
   ${hint("Bir dili veya iki dili de doldur. Araştırma oluştururken tüm yöntemler için tek dil seçilir. Çeviride sınırları, örnekleri ve başarı koşullarını sabit tut.")}
   ${Object.entries(languages)
     .map(
       ([l, t]) =>
         `<div class="choice fields"><h3>${t}</h3>${field(l, "İlk istek", 5)}${data.sdd || data[l + "_change"] ? field(l + "_change", "Yeni oturumdaki istek", 3, data.sdd ? "İlk istekle birlikte yalnız ikinci oturumda iletilir." : "Tek aşama için temizle.") : ""}</div>`,
     )
     .join("")}
   ${code("starter", "Başlangıç · main.py", 9, "Python 3.12 · Standart girdiden bir JSON değeri oku. Tek satırda boşluksuz, ASCII kaçışlı JSON ve sonuna satır sonu yaz.")}
   ${hint("Yalnız seçtiğin soru metni, başlangıç kodu ve açık örnekleri paylaş. Bağlantıları, beklenen özel sonuçları ve çözümleri bu alanlara ekleme.", "warn")}`
  }
  function tests() {
    return `<h2>Açık örnekler ve gizli testler</h2>
  <small>Açık çiftler examples.json içinde ajana verilir. Gizli testlerin tamamı kritiktir. G1 biçimi, G2 doğru davranışı, G3 proje kurallarını veya veri bütünlüğünü sınar. Her biri için ayrı bir gizli girdi yaz.</small>
  ${data.checks
    .map((t, i) => {
      const k = "checks." + i + "."
      return `<div class="choice fields"><div class="row"><b>${i + 1} · ${scopes[t.scope]}</b>${remove("checks", i)}</div><div class="two">${field(k + "id", "Test adı", 0, t.scope === "change" ? "change_ öneki otomatik eklenir." : "Örneğin empty-list")}${choice(k + "scope", "Görünürlük", scopes)}</div>
  ${t.scope === "public" ? "" : choice(k + "gate", "Zorunlu kontrol", gateNames) + field(k + "requirement", "Gereksinim adı", 0, "Aynı kural için aynı kısa adı kullan. Jev ile ortaksa ölçütün kısa adını yaz. Boşsa test adı kullanılır. Yalnız zorunlu kontrol için - yaz.")}
  <div class="two">${code(k + "sample", "Girdi · JSON", 3)}${code(k + "expected", "Beklenen çıktı · JSON", 3)}</div></div>`
    })
    .join("")}
  ${action("＋ Test ekle", "add:checks")}`
  }
  function refs() {
    const opts = { "": "Gizli testi seç" }
    for (const t of data.checks)
      if (t.scope !== "public" && t.id) {
        const name = (t.scope === "change" ? "change_" : "") + t.id
        opts[name] = name
      }
    return `<h2>Dört örnek uygulama</h2>${hint("İki farklı doğru çözüm bütün testleri geçmeli. Her hatalı çözüm seçtiğin gizli testte yanlış çıktı vermeli. Bir programın çökmesi yeterli sayılmaz.")}
  ${names.map((label, i) => `<div class="choice fields">${code("refs." + i, label + " · main.py", 12)}${i > 1 ? choice("failures." + (i - 2), "Hatayı hangi test yakalamalı?", opts) : ""}</div>`).join("")}`
  }
  function judge() {
    return `<h2>Nitel ölçütler · İsteğe bağlı</h2><small>Ayrı işlevsel pilotta Jev için yerel testlerden farklı kalite ölçütleri kullan. Diğer planlarda aynı davranışı puanlayan testleri ölçütün kısa adına bağla. Jev seçilirse örnek kodu ve ölçüt gönderilir. Beklenen etiketler yerelde kalır.</small>
  ${data.criteria
    .map((c, i) => {
      const k = "criteria." + i + "."
      return `<div class="choice fields"><div class="row"><b>Ölçüt ${i + 1}</b>${remove("criteria", i)}</div>
   ${field(k + "id", "Kısa ad")}${field(k + "question", "İnceleme sorusu", 3)}
   <div class="two">${field(k + "passed", "Geçme koşulu", 3)}${field(k + "failed", "Kalma koşulu", 3)}</div>
   <h3>Beklenen kararlar</h3><div class="two">${names.map((name, j) => choice(k + "labels." + j, name, j < 2 ? { pass: "Geçer" } : { pass: "Geçer", fail: "Kalır" })).join("")}</div></div>`
    })
    .join("")}
  ${action("＋ Ölçüt ekle", "add:criteria")}
  <h2>Jev’e gösterilecek kodlar</h2><small>Boş alan aynı sıradaki referansı kullanır. Ayrı işlevsel pilot için son iki alana yalnızca kalite ölçütünde kusurlu örnekler yaz. Dört örnek de yerel testleri geçmeli.</small>
  ${names.map((t, i) => `<details class="choice"><summary>${t} · ${data.anchors[i].trim() ? "Özel kod" : "Referans"}</summary>${code("anchors." + i, "Özel main.py", 9)}<details><summary>Bağlı referansı gör</summary><pre>${e(data.refs[i])}</pre></details></details>`).join("")}`
  }

  function proof() {
    const p = dirty ? null : row?.proof
    return `<h2>Vaka doğrulaması</h2>
   <p>Kaydedilen sürümün başlangıç kodu, iki doğru ve iki hatalı çözümü ile Jev kontrol örnekleri ağ erişimi kapalı Docker ortamında sınanır.</p>
   ${hint("Canlı model veya Jev çağrısı yapılmaz. Hakemin gerçek kararları ayrıca pilot aşamasında ölçülür.")}
   ${result ? hint(result, "warn") : ""}
   ${
     p
       ? `<h3>${p.tests} örnek ve test · Doğrulandı</h3>
   <div class="scroll report"><table><thead><tr><th>Kod</th><th>Geçemediği testler</th></tr></thead><tbody>${Object.entries(
     p.outcomes,
   )
     .map(
       ([k, failed]) => `<tr><td>${e(k)}</td><td>${e(failed.join(", ") || "Tümü geçti")}</td></tr>`,
     )
     .join("")}</tbody></table></div><small>${e(p.utc)}</small>
   <div class="actions">${use({ id: row.id, languages: Object.keys(languages).filter((l) => data[l].trim()) })}</div>`
       : !row || dirty
         ? hint("Doğrulama için önce bu sürümü kaydet.", "warn")
         : busy
           ? hint("Docker denetimi sürüyor. Bu işlem birkaç dakika sürebilir.")
           : browserMode ? hint("Docker doğrulaması yerel Studio’da yapılır. Taslağı kaydet ve Ayarlar’dan yedeğini indir.", "warn") : action("Docker’da doğrula", "verify", "primary")
   }
   <h3>Ajanın göreceği örnekler</h3><pre>${e(
     data.checks
       .filter((c) => c.scope === "public")
       .map((t) => t.sample + " → " + t.expected)
       .join("\n") || "Açık örnek eklenmedi.",
   )}</pre>
   <small>Kaynaklar, gizli test dosyaları, referanslar, diğer dildeki soru ve Jev etiketleri ajanın başlangıç dizinine kopyalanmaz.</small>`
  }
  function draw() {
    const orig = row?.case.slug === data.slug
    app.innerHTML = `<div class="row"><div>${link("cases", "← Vaka bankası", "quiet")}<h1>${e(row?.case.title || "Vaka hazırla")}</h1></div>
  <div class="actions"><span id="case-status" class="muted">${dirty ? "Kaydedilmedi" : row ? "v" + row.version : "Yeni taslak"}</span>${action(row && orig ? "Yeni sürüm kaydet" : "Taslağı kaydet", "save", "primary")}</div></div>
  <div class="case-layout section"><div class="stack sticky"><div class="card case-tabs">${tabs.map((t, i) => action(i + 1 + " · " + t, "tab:" + i, tab === i ? "active" : "")).join("")}</div>
  <div class="card"><h3>Gizlilik</h3><p class="compact muted">Vaka bankası yereldir. Gizli alanların içeriğini açık örneklere veya istemlere kopyalama.</p>
  ${
    row
      ? `<p class="compact">Sürümler</p><div class="shelf">${items
          .filter((x) => x.slug === row.case.slug)
          .map((x) => link("case/" + x.id, "v" + x.version + (x.verified ? " ✓" : ""), "quiet"))
          .join("")}</div>`
      : ""
  }</div></div>
  <section class="card fields" id="case-content">${[evidence, prompts, tests, refs, judge, proof][tab]()}
  <div class="row">${tab ? action("← Önceki", "tab:" + (tab - 1)) : "<span></span>"}${tab < 5 ? action("Sonraki · " + tabs[tab + 1] + " →", "tab:" + (tab + 1)) : ""}</div></section></div>`
    if (busy) $$('[data-case="save"],[data-case="verify"]').forEach((b) => (b.disabled = true))
  }
  function edits() {
    dirty = true
    $("#case-status").textContent = "Kaydedilmedi"
  }
  async function wait(g) {
    if (g !== generation) return
    try {
      const j = await api("job")
      if (g !== generation) return
      if (j.running) {
        poll = setTimeout(() => wait(g), 1800)
        return
      }
      busy = false
      if (j.id === row?.id) {
        result = j.ok ? "" : j.message
        if (j.ok) {
          const r = await api("case-get", { id: row.id })
          if (g !== generation) return
          row = r
        }
      }
      draw()
    } catch (err) {
      notify(err.message)
    }
  }
  async function show(page, key, mode, g) {
    const library = await api("cases")
    if (g !== generation) return
    leads = library.leads || []
    items = library.items
    result = ""
    dirty = false
    tab = 0
    busy = !!library.job?.running
    if (page === "cases") {
      app.innerHTML = bank()
      scrollTo(0, 0)
      return
    }
    let record = null,
      obj
    if (key === "lead") {
      const lead = leads.find((x) => String(x.issue) === mode)
      if (!lead) throw Error("Kaynak bulunamadı.")
      obj = empty()
      obj.slug = obj.family = "issue-" + lead.issue
      obj.title = lead.title
      obj.sources = [{ title: lead.title, url: lead.url, opened: lead.opened, note: "" }]
    } else if (key === "new") obj = empty()
    else if (key === "dates" || key === "keys") {
      obj = await api("case-template", { key, sdd: mode === "sdd" })
      if (mode !== "sdd") obj.slug += "-single"
      if (items.some((x) => x.slug === obj.slug)) obj.slug += "-copy-" + Date.now().toString(36)
    } else {
      record = await api("case-get", { id: key })
      obj = structuredClone(record.case)
      if (mode === "verify" || (library.job?.id === key && busy)) tab = 5
      if (library.job?.id === key && library.job.ok === false) result = library.job.message
    }
    if (g !== generation) return
    data = obj
    row = record
    draw()
    scrollTo(0, 0)
    if (busy) wait(g)
  }
  document.addEventListener("input", (ev) => {
    const k = ev.target.dataset.bind
    if (!k) return
    const parts = k.split("."),
      key = parts.pop()
    const target = parts.reduce((x, j) => x[j], data)
    target[key] = key === "sdd" ? ev.target.value === "true" : ev.target.value
    edits()
    if (ev.target.tagName === "SELECT") draw()
  })
  document.addEventListener("click", async (ev) => {
    const b = ev.target.closest("[data-case]")
    if (!b) return
    const [op, k, i] = b.dataset.case.split(":")
    try {
      if (op === "tab") {
        tab = Number(k)
        draw()
        scrollTo(0, 0)
        return
      }
      if (op === "save") {
        if (!/^[a-z][a-z0-9_-]{0,47}$/.test(data.slug) || !data.title.trim()) {
          notify(
            "Başlık ve 1–48 karakterli kısa ad gerekli. Küçük Latin harfiyle başla, rakam, tire ve alt çizgi kullanabilirsin.",
          )
          return
        }
        if (row && !dirty) {
          notify("Bu sürüm zaten kaydedildi.")
          return
        }
        b.disabled = true
        const stored = await api("case-save", {
          case: data,
          parent: row?.case.slug === data.slug ? row.version : 0,
        })
        dirty = false
        location.hash = "case/" + stored.id + "/verify"
        notify("Vaka sürümü kaydedildi.")
        return
      }
      if (op === "verify") {
        b.disabled = true
        await api("case-verify", { id: row.id, digest: row.digest })
        result = ""
        busy = true
        draw()
        wait(generation)
        return
      }
      if (op === "add")
        data[k].push({ checks: () => test("G2"), sources: source, criteria: criterion }[k]())
      if (op === "remove") {
        if (!confirm("Bu satırı taslaktan kaldırmak istiyor musun?")) return
        data[k].splice(Number(i), 1)
      }
      edits()
      draw()
    } catch (err) {
      b.disabled = false
      notify(err.message)
    }
  })
  document.addEventListener("click", (ev) => {
    if (!dirty || !$("#case-content")) return
    const link = ev.target.closest("a")
    if (
      link &&
      link.hash &&
      link.hash !== location.hash &&
      !confirm("Kaydedilmemiş değişiklikler kaybolacak. Devam edilsin mi?")
    )
      ev.preventDefault()
  })
  window.addEventListener("beforeunload", (ev) => {
    if (dirty && $("#case-content")) {
      ev.preventDefault()
      ev.returnValue = true
    }
  })
  return show
})()
function showBank(...args) {
  return CaseUI(...args)
}
