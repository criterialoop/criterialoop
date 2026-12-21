"use strict"

async function budgetView(root, source) {
  root.className = "allocation"
  root.innerHTML = hint("Sınırlar ve pilot kontrol ediliyor…")
  let first
  try {
    first = await api("budget", source)
  } catch (err) {
    root.innerHTML = hint(err.message, "danger")
    return
  }
  if (!root.isConnected) return
  const demo = first.source === "example",
    draft = first.source === "draft"
  const field = (label, key, value, max, note = "", min = 1, attrs = "required") =>
    input(label, key, value, note, "number", `${attrs} min="${min}" max="${max}" step="1"`)
  root.innerHTML = `<div class="budget-layout">
 <section class="card fields budget-controls">
 <div class="row"><h2>Plan sınırları</h2><button type="button" class="quiet" data-reset>Sıfırla</button></div>
 ${demo || draft ? "" : `<button type="button" data-resume ${first.has_draft ? "" : "hidden"}>Kayıtlı tasarıma dön →</button>`}
 <small>${demo ? "Yapay örnek" : draft ? "Kaydedilmemiş taslak" : "Kayıtlı plan"} · ${n(first.saved_runs)} koşu ve ${n(first.saved_judge)} Jev isteği</small>
 <div class="two">${field("Toplam koşu", "runs", first.saved_runs, 100000)}${field("Jev isteği", "judge", first.saved_judge, 1e12, "", 0)}</div>
 <small>Yeni sürümün pilotu ve ana deneyi dahildir. Bir koşu bir modelin bir soruyu bir yöntemle bir kez denemesidir. Jev seçilirse her çözümü iki kez, ayrıca her soru için dört kontrol örneğini ikişer kez inceler.</small>
 ${demo ? `<div class="two">${field("Model sayısı", "example_models", first.profiles, 10)}${input("Anlamlı fark (puan)", "example_margin", first.margin, "", "number", 'min="0.001" max="99.999" step="any" required')}</div>` : `<small>${first.profiles} model profili · ${first.arms} yöntem · ${first.questions} seçili soru · ${first.planned_pilot} pilot ve ${first.planned_repeats} ana tekrar</small>`}
 ${select(
   "Neye öncelik verelim?",
   "priority",
   [
     ["scope", "Model sayısını koru"],
     ["precision", first.calibrated ? "Tahmini hatayı azalt" : "Daha çok bağımsız soru"],
   ],
   "scope",
 )}
 <div class="two">${field("En az model", "min_models", 1, demo ? 10 : first.profiles)}${field("En az ana tekrar", "min_repeats", 1, first.max_repeats)}</div>
 <div class="two">${field("Soru sınırı", "max_questions", "", 100000, "Boşsa bütçe belirler", 1, 'placeholder="İsteğe bağlı"')}${field("Yedek pay (%)", "reserve", 0, 90, "İki sınırdan da ayrılır", 0)}</div>
 <small>Aynı modelin farklı efor ayarları ayrı profil sayılır. Pilot kapsamı ve ana tekrar sayısı ayrı hesaplanır.</small>
 ${demo || draft ? "" : link("study/" + source.id + "/costs", "Kayıtlı planın maliyetini hesapla →") + link("budget", "Örnek senaryoyu aç →")}
 </section><div class="stack budget-result" aria-live="polite"></div></div>`
  const panel = root.querySelector(".budget-result"),
    controls = root.querySelector(".budget-controls")
  const fields = [...controls.querySelectorAll("input, select")]
  const initial = fields.map((x) => x.value)
  const resume = controls.querySelector("[data-resume]")
  const openDesign = async (selection) => {
    try {
      await transferView(root, source.id, selection, () => {
        resume.hidden = false
      })
    } catch (err) {
      notify(err.message)
    }
  }
  if (resume) resume.onclick = () => openDesign(null)
  let seq = 0,
    timer
  function draw(r) {
    panel.innerHTML = budgetReport(r)
    panel.querySelector("[data-export]").onclick = () =>
      save("v3-butce.json", JSON.stringify(r, null, 2))
    panel.onclick = (ev) => {
      const apply = ev.target.closest("[data-apply]")
      if (apply && r.signature && r.chosen) {
        const [models, repeats, questions] = apply.dataset.apply.split("/").map(Number)
        openDesign({ signature: r.signature, limits: r.limits, models, repeats, questions })
      }
      if (ev.target.closest("[data-minimum]")) {
        const min = r.alternatives.at(-1).minimum
        const fit = (x) => Math.ceil((x * 100) / (100 - r.limits.reserve))
        controls.querySelector('[name="runs"]').value = Math.max(r.limits.runs, fit(min.runs))
        controls.querySelector('[name="judge"]').value = Math.max(
          r.limits.judge,
          fit(min.judge_calls),
        )
        controls.querySelector('[name="max_questions"]').value = r.floor
        refresh()
      }
    }
    const picker = panel.querySelector("[data-picker]")
    const show = () => {
      panel.querySelector(".repeat-options").innerHTML = repeatTable(
        r,
        r.alternatives[picker.selectedIndex],
      )
    }
    picker.onchange = show
    show()
  }
  function refresh() {
    const index = ++seq
    clearTimeout(timer)
    const invalid = fields.find((x) => !x.checkValidity())
    if (invalid) {
      panel.innerHTML = hint(
        "Geçerli bir değer gir. " +
          invalid.closest("label").firstChild.textContent +
          " · " +
          invalid.min +
          " – " +
          invalid.max,
        "warn",
      )
      return
    }
    const args = { ...source, limits: {} }
    for (const f of fields) {
      const target = f.name.startsWith("example_") ? args : args.limits
      target[f.name] = f.name === "priority" ? f.value : f.value === "" ? null : Number(f.value)
    }
    panel.innerHTML = hint("Yeniden hesaplanıyor…")
    timer = setTimeout(async () => {
      try {
        const r = await api("budget", args)
        if (root.isConnected && index === seq) draw(r)
      } catch (err) {
        if (index === seq) panel.innerHTML = hint(err.message, "danger")
      }
    }, 240)
  }
  controls.oninput = refresh
  controls.querySelector("[data-reset]").onclick = () => {
    ++seq
    clearTimeout(timer)
    fields.forEach((f, i) => (f.value = initial[i]))
    draw(first)
  }
  draw(first)
}

const budgetFmt = (x) => Number(x).toLocaleString("tr-TR", { maximumFractionDigits: 2 })
const budgetTable = (
  headers,
  rows,
) => `<div class="scroll report"><table class="validation-data"><thead><tr>${headers.map((h) => `<th scope="col">${h}</th>`).join("")}</tr></thead>
<tbody>${rows.map(([active, ...cells]) => `<tr class="${active ? "budget-selected" : ""}">${cells.map((c, i) => (i ? `<td>${c}</td>` : `<th scope="row">${c}</th>`)).join("")}</tr>`).join("")}</tbody></table></div>`
const budgetLimit = (c) =>
  c.limited.map((x) => ({ runs: "Koşu", judge: "Jev", questions: "Soru sayısı" })[x]).join(" + ")
function applyBudget(c, primary = false) {
  return `<button type="button" class="${primary ? "primary" : "quiet"}" data-apply="${c.models}/${c.repeats}/${c.questions}" aria-label="${c.models} profil, ${c.questions} soru ve ${c.repeats} ana tekrarı tasarıma aktar">${primary ? "Öneriyi tasarıma aktar →" : "Aktar"}</button>`
}
function repeatTable(r, a) {
  return budgetTable(
    [
      "Tekrar",
      "Soru",
      "Koşu",
      "Jev",
      ...(r.calibrated ? ["Tahmini hata"] : []),
      ...(!r.sdd && r.margin ? ["En iyi durumda fark"] : []),
      "Sınır",
      ...(r.signature && r.chosen ? ["Tasarım"] : []),
    ],
    a.options.map((c) => [
      c.models === r.chosen?.models && c.repeats === r.chosen?.repeats,
      c.repeats,
      n(c.questions),
      n(c.runs),
      n(c.judge_calls),
      ...(r.calibrated ? [c.se == null ? "—" : budgetFmt(c.se)] : []),
      ...(!r.sdd && r.margin ? [c.gain == null ? "—" : budgetFmt(c.gain) + " puan"] : []),
      c.questions < r.floor ? "Soru yetersiz" : !c.eligible ? "Eşik aşılamaz" : budgetLimit(c),
      ...(r.signature && r.chosen ? [c.eligible ? applyBudget(c) : "—"] : []),
    ]),
  )
}

function budgetReport(r) {
  const c = r.chosen,
    fmt = budgetFmt
  const a = r.alternatives.find((x) => x.models === c?.models) || r.alternatives.at(-1)
  const scope = r.limits.priority === "scope"
  const num = (v, label) => `<div><b>${n(v)}</b><small>${label}</small></div>`
  const meter = (label, used, total, detail) =>
    `<div class="budget-meter"><div class="row"><b>${label}</b><span>${n(used)} / ${n(total)}</span></div><meter value="${used}" max="${total}"></meter><small>${detail} · ${n(total - used)} boşta</small></div>`
  const extra = (v, total) =>
    n(Math.max(0, Math.ceil((100 * v) / (100 - r.limits.reserve)) - total))
  const missing = r.missing.length
    ? hint("Karar için önceden belirlenmesi gerekenler · " + r.missing.join(", ") + ".", "warn")
    : ""
  const notice = `<small>${r.limits.reserve ? "%" + r.limits.reserve + " yedek ayrıldı. " : ""}Planlama için ${n(r.runs)} koşu ve ${n(r.judge)} Jev isteği kullanılabilir.${r.limits.runs !== r.saved_runs || r.limits.judge !== r.saved_judge ? " Sınırları yalnızca bu senaryoda değiştirdin." : ""}</small>`
  const no = () => {
    const min = a.minimum
    const lower = r.alternatives[0]
    return `<section class="card">
    <div class="over">${r.issues.length ? "Öneri beklemede" : "Bu sınırlarla uygun plan yok"}</div>
    <h2>${r.issues.length ? "Önce kalibrasyonu ve soruları incele" : a.options[0].questions < r.floor ? a.models + " profille en fazla " + n(a.options[0].questions) + " soru sığıyor" : "Fayda eşiği bu tasarımla aşılamıyor"}</h2>
    ${r.issues.map((t) => hint(t, "warn")).join("")}
    <p>${a.models} model profili, ${r.arms} yöntem, ${r.pilot_k} pilot ve ${r.limits.min_repeats} ana tekrar için ${n(r.floor)} bağımsız sorunun maliyeti</p>
    <div class="metrics">${num(min.runs, "Koşu")}${num(min.judge_calls, "Jev isteği")}</div>
    ${!min.fits ? hint("Bu dağılım için gereken ek bütçe · " + extra(min.runs, r.limits.runs) + " koşu ve " + extra(min.judge_calls, r.limits.judge) + " Jev isteği.", "warn") : ""}
    ${r.limits.max_questions && r.limits.max_questions < r.floor ? hint("Belirlediğin soru sayısı gereken " + r.floor + " sorunun altında. Fazladan tekrar bu açığı kapatmaz.", "warn") : ""}
    ${lower !== a ? `<p>${lower.models} profil seçeneğinde aynı soru sayısı için ${n(lower.minimum.runs)} koşu ve ${n(lower.minimum.judge_calls)} Jev isteği gerekiyor.</p>` : ""}
    ${notice}${missing}
    ${r.signature && !r.issues.length && a.options[0].questions < r.floor && Math.ceil((min.runs * 100) / (100 - r.limits.reserve)) <= 100000 ? `<p><button type="button" data-minimum>${n(r.floor)} soruluk senaryoyu dene</button></p><small>Yalnızca bu hesapta gerekli sınırları ve soru hedefini ayarlar. Kayıtlı bütçe değişmez.</small>` : ""}</section>`
  }
  const yes = () => {
    const q = c.questions
    const need = Math.max(0, q - r.independent)
    const quality =
      r.sdd && !r.missing.length
        ? `<p>${a.quality_floor ? "Her soruda iki yöntemin kalite sonuçları aynı kalırsa iki güvenlik koşulunu gösterebilmek için en az " + n(a.quality_floor) + " soru gerekir." : "Kalite farkları sıfırken seçtiğin toleranslar arama aralığında doğrulanamıyor."}</p>${!a.quality_floor || q < a.quality_floor ? hint("Kalite sonuçları her soruda aynı kalsa bile bu seçenekte kalite koruması doğrulanamaz. Hız tek başına yeterli olmaz.", "warn") : ""}`
        : ""
    const next = a.options.find((x) => x.repeats === c.repeats + 1)
    return `<section class="card">
    <div class="row"><div class="over">${r.calibrated ? "Kalibrasyona dayalı öneri" : "Bütçeye göre ön plan"}</div>${pill("V3 · " + r.arms + " yöntem")}</div>
    <div class="budget-nums">${num(q, "Bağımsız soru")}${num(c.models, "Model profili")}${num(c.repeats, "Ana tekrar")}</div>
    <p>${r.pilot_k} pilot tekrarı · Her vaka, yöntem ve profil için ${c.repeats} ana deneme. ${r.source === "example" ? "Bu örnekteki tüm soruların hazırlanması gerekir." : need ? n(need) + " ek bağımsız soru hazırlanmalı." : "Seçili soru sayısı yeterli."}</p>
    ${c.models < r.profiles ? hint("Profil sayısı " + r.profiles + " yerine " + c.models + " olur. Hangi modellerin kapsama gireceğini sonuçları görmeden önce belirle.", "warn") : ""}
    ${meter("Koşu", c.runs, r.runs, n(c.pilot) + " pilot + " + n(c.main) + " ana koşu")}
    ${c.judge_calls ? meter("Jev isteği", c.judge_calls, r.judge, n(2 * c.runs) + " puanlama + " + n(8 * q) + " kontrol") : hint("Jev kapalı · 0 istek")}
    ${notice}
    ${r.signature ? `<div class="actions">${applyBudget(c, true)}</div><small>Önce yeni sürümün tasarımını incele. Alt tablodan farklı bir dağılım da seçebilirsin.</small>` : ""}
    <h3>Neden bu dağılım?</h3>
    <p>${scope ? "Önce sığan en fazla model profilini koruduk. " : "Profil sayısını azaltmaya izin verdin. "}${r.calibrated ? "Uygun seçenekler arasında en yüksek tahmini standart hatayı en aza indirdik. Tahmini hata " + fmt(c.se) + (r.sdd ? " saniye." : " yüzde puan.") : "Doğrulanmış pilot olmadığı için bağımsız soru sayısını artırdık. Aynı sayıda soruda daha az koşu kullanan seçeneği aldık."} Sınırlayan etken · ${budgetLimit(c)}.${next ? " Ana tekrarı " + next.repeats + " yaparsan aynı profil sayısında " + n(next.questions) + " soru sığar." : ""}</p>
    ${c.between_share != null ? hint("En yüksek tahmini hataya sahip profilde değişkenliğin yaklaşık %" + fmt(c.between_share * 100) + " kadarı soru farklarından, %" + fmt((1 - c.between_share) * 100) + " kadarı tekrarlar arasındaki farklardan geliyor. Bu oranlar pilotun yeni soruları temsil ettiğini varsayar.") : ""}
    ${c.repeats === 1 ? hint("Tek ana tekrarla sorular arasında karşılaştırma yapılır. Aynı soruda tutarlılığı ölçmek istiyorsan en az ana tekrarı artır.") : ""}
    ${missing}${quality}
    ${c.tail_seconds != null ? `<p>V3, belgeli toplam süre sınırı olmadığı için süre aralığını her iki yönde ${fmt(c.tail_seconds)} saniye genişletir. Bu kontrol başarı ve gerileme koşullarına eklenir.</p>` : ""}
    ${c.gain != null ? `<p><b>V3’ün pratik fark eşiği ${fmt(r.margin)} yüzde puan.</b> Bu dağılımda en elverişli sonuçlarda bile fayda kararı için model başına gözlenen farkın yaklaşık ${fmt(c.gain)} puanı bulması gerekir. Sorular arasında değişkenlik arttığında daha büyük bir fark gerekebilir.</p>` : ""}
    </section>`
  }
  return (
    (c ? yes() : no()) +
    `<section class="card">
 <h2>Model sayısı neyi değiştiriyor?</h2>
 <small>Her satırda ${r.issues.length ? "en az tekrarla sığan" : "o profil sayısında seçilen veya alt sınır sağlanamıyorsa sığan en fazla"} soru sayısı gösterilir.</small>
 ${budgetTable(
   ["Model", "Soru", "Ana tekrar", "Koşu", "Jev", "Durum"],
   r.alternatives.map((x) => {
     const v = (!r.issues.length && x.best) || x.options[0]
     return [
       x.models === c?.models,
       x.models,
       n(v.questions),
       v.repeats,
       n(v.runs),
       n(v.judge_calls),
       r.issues.length
         ? "İncele"
         : x.models === c?.models
           ? "Seçilen"
           : !x.best
             ? v.questions < r.floor
               ? "Soru yetersiz"
               : "Eşik aşılamaz"
             : "Alternatif",
     ]
   }),
 )}
 <div class="row"><h3>Tekrarları karşılaştır</h3><select data-picker aria-label="Karşılaştırılacak profil sayısı">${r.alternatives.map((x) => `<option ${x === a ? "selected" : ""}>${x.models} profil</option>`).join("")}</select></div>
 <div class="repeat-options"></div>
 <small>Her satır o tekrar sayısında sığan en geniş soru kümesini gösterir. ${r.calibrated ? "Tahmini standart hata " + (r.sdd ? "saniye" : "yüzde puan") + " cinsinden." : ""}</small>
 </section>
 <section class="card"><h2>Güvenilirlik sınırları</h2>
 <p>V3 her profilde en az ${r.minimum} bağımsız soru ister. ${r.floor > r.minimum ? "Seçili " + n(r.floor) + " sorunun tümü korundu. " : ""}Bir soruyu tekrar etmek bağımsız soru sayısını artırmaz. En az 9 bağımsız soru ve 4 tekrarlı, onaylı bir pilotla tahmini hatayı karşılaştırabiliriz. Bu sayfa %${fmt(100 * r.power_target)} güç hedefine ulaşıldığını doğrulamaz.</p>
 <details><summary>V3 kontrolleri nasıl hesaba katıldı?</summary>
 <p>${a.models} profil için toplam hata bütçesi %${fmt(100 * r.alpha)}, ${a.comparisons} karşılaştırmaya bölünür. ${r.sdd ? "Süre, tam başarı ve gerileme birlikte kontrol edilir. Pilotla planlarken aynı profil sayısında mümkünse iki kalite ölçütü sabit kaldığında toleransları doğrulayabilecek kadar soru ayırırız. " + (r.bound ? "Belgeli süre sınırı " + fmt(r.bound) + " saniye." : "Süre aşımı riski ayrıca incelenir.") : "Başarı farkı ilk iki yönteme aittir. Ek yöntemlerin maliyeti de sayılır. En iyi durum hesabı farkı sorulara olabildiğince eşit dağıtır, en olumlu soruyu çıkarır ve V3’ün tek veya çok tekrar kuralını uygular. Bu sayı tahmin veya garanti değildir."}</p>
 <p>Kalibrasyon tamamlanıp onaylandıktan sonra her profilin sorular arası ve aynı sorudaki değişkenliği ayrı ölçülür. Daha çok tekrar yalnızca ikinci bileşeni azaltır. Model sayısını azaltsan bile seçili profiller arasındaki en yüksek tahmini hata hesaba katılır. ${r.sdd ? "Bu hata yalnız süreye aittir." : ""}</p>
 </details>
 <details><summary>Bütçe ve onay</summary><p>Yeni bir sürüm için tüm sorular yeniden kalibre edilir. Eski sürümlerin maliyeti, yeniden denemeler ve parasal ücretler dahil olmaz. Önceden harcadığın miktarı düşerek yeni sürüme ayırabileceğin sınırları gir. Toplam koşu sayısı soru × profil × yöntem × (pilot + ana tekrar). Jev isteği toplam koşunun iki katı ve soru başına sekiz ek istektir.</p></details>
 <p>Bu hesap kayıtlı planı değiştirmez, onay vermez veya koşu başlatmaz. Soruları hazırlayıp yeni sürümü kalibre et.</p>
 <button data-export type="button">Seçenekleri indir · JSON</button></section>`
  )
}
