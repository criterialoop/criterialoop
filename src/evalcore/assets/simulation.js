"use strict"
function simulationView(first, second, key, replication) {
  const report = replication ? second : first
  const other = replication ? first : second
  const suffix = replication ? "/check" : ""
  const { cases, draws } = report
  const labels = {
    benefit: "Fayda",
    harm: "Zarar",
    equivalent: "Eşdeğerlik",
    boundary: "Tam eşikte",
    uncertain: "Kanıt yetersiz",
  }
  const fmt = (x) => (x || 0).toLocaleString("tr-TR", { maximumFractionDigits: 2 })
  const pct = (x) => "%" + fmt(100 * x)
  const rate = (x) => pct(x / draws)
  const wrong = (c, k) => k !== "uncertain" && k !== c.target
  const risky = cases.filter((c) => c.wrong || c.previous.wrong)
  const c = cases.find((c) => c.key === key) || cases[0]
  const comparison = other.cases.find((x) => x.key === c.key)
  const rows = Object.keys(c.counts)
  const right = c.counts[c.target] || 0
  const unit = c.rate ? "puan" : "sn"
  const thresholds = c.rate
    ? "Başarı farkı eşiği ±10 puan"
    : "Süre eşiği ±15 sn · İzin verilen tam başarı kaybı ve gerileme artışı ayrı ayrı 5 puan"
  const anyError = (x) => x.previous.wrong || x.wrong
  const rightOf = (x) => x.counts[c.target] || 0
  const delta = (v) => (v > 0 ? "+" : "") + fmt((v / draws) * 100) + " puan"
  const old = c.previous
  const withheld = c.counts.uncertain - old.counts.uncertain
  const lost = rightOf(old) - right
  const prevented = old.wrong - c.wrong
  const totals = (items) =>
    items.reduce(
      (acc, x) => {
        for (const [key, r] of [
          ["a", x.previous],
          ["b", x],
        ]) {
          acc[key][0] += r.wrong
          acc[key][1] += r.counts[x.target] || 0
          acc[key][2] += r.counts.uncertain
        }
        return acc
      },
      { a: [0, 0, 0], b: [0, 0, 0] },
    )
  const all = totals([...first.cases, ...second.cases])
  const combined = `<section class="sim-totals"><div><b>İki seri · 60.000 deney</b><small>Eski → Yeni</small></div>${["Yanlış karar", "Doğru karar", "Karar yok"].map((l, i) => `<div><small>${l}</small><b>${n(all.a[i])} → ${n(all.b[i])}</b></div>`).join("")}</section><p class="compact sim-warning">Hata azaldı, ancak ${n(all.a[1] - all.b[1])} doğru karar da ertelendi. Sayılar yalnızca bu yapay koşullara aittir.</p>`
  const title = `<div class="shelf">${link("validation", "← V2 ve V3 karşılaştırması")} ${pill("Arşiv · V1 ve V2 · Komutlar 8c4dc0d sürümü içindir")}</div><div class="row"><div>${head("Yapay veri · Aynı deneyler", "Arşiv · V1 ve V2", n(cases.length * draws) + " eşleştirilmiş deney · " + n(cases.length) + " senaryo · Aynı sorular, süreler ve sonuçlar")}</div>
 <button id="sim-export">Seçili seriyi indir ↓</button></div>${combined}
 <div class="shelf sim-toggle">
 ${link("simulation/" + c.key, "İlk seri · 40.000 deney", replication ? "button" : "button primary")}
 ${link("simulation/" + c.key + "/check", "Tekrar kontrolü · 20.000 deney", replication ? "button primary" : "button")}
 <button id="sim-summary">Tüm senaryolar</button>
 </div>`
  const menu = `<aside class="card sim-menu"><div class="row"><h2>Senaryolar</h2><small>Hata · Eski → Yeni</small></div>
 <label class="row"><input type="checkbox" id="sim-filter"> İki motordan birinin yanıldığı örnekler</label>
 <div class="sim-items">${cases.map((x) => `<a href="#simulation/${x.key}${suffix}" data-errors="${anyError(x)}" ${x === c ? 'aria-current="true"' : ""}><span>${e(x.title)}</span><b>${rate(x.previous.wrong)} → ${rate(x.wrong)}</b></a>`).join("")}</div></aside>`
  const bar = (x, caption) => `<div class="sim-row"><strong>${caption}</strong>
 <div class="sim-strip" role="img" aria-label="${rate(x.wrong)} yanlış, ${rate(rightOf(x))} doğru, ${rate(x.counts.uncertain)} kararsız"><i style="width:${(100 * x.wrong) / draws}%"></i><i style="width:${(100 * rightOf(x)) / draws}%"></i><i style="width:${(100 * x.counts.uncertain) / draws}%"></i></div></div>`
  const compareTable =
    () => `<div class="scroll report"><table class="sim-all"><thead><tr><th>Senaryo</th><th>Yanlış</th><th>Doğru</th><th>Karar yok</th></tr></thead>
 <tbody>${cases.map((x) => `<tr><td>${link("simulation/" + x.key + suffix, x.title, "")}</td><td>${n(x.previous.wrong)} → ${n(x.wrong)}</td><td>${n(x.previous.counts[x.target] || 0)} → ${n(x.counts[x.target] || 0)}</td><td>${n(x.previous.counts.uncertain)} → ${n(x.counts.uncertain)}</td></tr>`).join("")}</tbody></table></div>`
  const overview = `<section class="card sim-overview">
 <div class="row"><div class="over">${n(c.q)} soru · ${c.repeats} tekrar · ${n(draws)} deney</div>${pill("Gerçek durum · " + labels[c.target])}</div>
 <h2>${e(c.title)}</h2>
 <p>${e(c.why)} ${c.shock ? "Tüm vakalar hesaba katıldığında B ortalama " + fmt(Math.abs(c.truth[0])) + " sn " + (c.truth[0] > 0 ? "daha hızlı." : "daha yavaş.") : ""}</p>
 ${bar(old, "Eski motor")}${bar(c, "Yeni motor")}
 <div class="sim-counts">${[
   [old.wrong, c.wrong, "Yanlış karar", "bad"],
   [rightOf(old), right, "Doğru karar", "good"],
   [old.counts.uncertain, c.counts.uncertain, "Karar yok", "hold"],
 ]
   .map(
     ([prior, v, label, cls]) =>
       `<div class="${cls}"><small>${label}</small><b>${rate(prior)} → ${rate(v)}</b><span>${n(prior)} → ${n(v)} deney</span><small>${prior === v ? "Değişmedi" : delta(v - prior)}</small></div>`,
   )
   .join("")}</div>
 <p class="sim-note">${withheld ? n(withheld) + " karar ertelendi. Eski motor bunların " + n(prevented) + " tanesinde yanılmış, " + n(lost) + " tanesinde doğru karar vermişti." : "Bu senaryoda iki motor da her deneyde aynı kararı verdi."} ${c.counts.uncertain === draws ? "Yeni motor bu senaryoda hiçbir kesin karar vermedi." : ""}</p>
 ${c.shock ? `<p class="compact">Seyrek olay ${n(c.absent)} deneyde hiç görülmedi. Bu deneylerdeki hata sayısı ${n(old.wrong_absent)} → ${n(c.wrong_absent)}. Olayın hiç görülmeme olasılığı ${pct(0.99 ** c.q)}.</p>` : ""}
 ${c.target === "boundary" ? hint("Gerçek değer tam sınırda. Her kesin karar yanlış sayılıyor. Kararı ertelemek bu durumda beklenen davranış.") : ""}
 ${Object.entries(c.changes)
   .map(
     ([prior, x]) =>
       `<div class="sim-change"><strong>Deney ${n(x.index + 1)} · ${labels[prior]} → ${labels[x.after]}</strong><p>${e(x.reason)} Gözlenen fark ${fmt(x.effect)} ${unit}, gerçek fark ${fmt(c.truth[0])} ${unit}.</p><details><summary>Bu deneyi yeniden üret</summary><code>python -m evalcore.simulation --case ${c.key} --seed ${report.seed} --index ${x.index}</code></details></div>`,
   )
   .join("")}
 ${c.wrong ? hint("Yeni motor bu senaryoda hâlâ hata verdi. Bir soruyu çıkarmak kararı değiştirmese bile rastgele örnekleme hatası mümkün. Aşağıdaki yanlış karar örneğini incele.", "warn") : ""}
 <div class="hint soft"><b>Araştırmada ne yapabilirim?</b> ${e(c.advice)}</div>
 <details class="sim-rates"><summary>Hata aralıkları ve diğer seri</summary>${[old, c].map((x, i) => `<p>${i ? "Yeni" : "Eski"} motor · Yanlış karar oranının %95 güven aralığı ${pct(x.interval[0])} – ${pct(x.interval[1])}. ${x.wrong + rightOf(x) ? n(x.wrong + rightOf(x)) + " kesin karar içinde yanlış oranı " + pct(x.wrong / (x.wrong + rightOf(x))) + "." : "Kesin karar yok."}</p>`).join("")}
 <p>Diğer seride ${n(other.draws)} deney için yanlış karar sayısı ${n(comparison.previous.wrong)} → ${n(comparison.wrong)}. Hiç hata görülmemesi riskin sıfır olduğunu göstermez.</p></details>
 </section>`
  const details = `<section class="card"><h2>Yeni motor hangi kararları verdi?</h2>
 <p class="compact muted">Önceden belirlenen gerçek fark ${fmt(c.truth[0])} ${unit}. ${!c.rate ? "Tam başarı kaybı ve gerileme artışı " + fmt(c.loss) + " puan. " : ""}${thresholds}.</p>
 <div class="sim-outcomes">${rows.map((k) => `<div><small>${labels[k]}</small><strong>${n(c.counts[k])}</strong><span class="${k === "uncertain" ? "hold" : wrong(c, k) ? "bad" : "good"}">${k === "uncertain" ? "Karar yok" : wrong(c, k) ? "Yanlış" : "Doğru"}</span></div>`).join("")}</div>
 <div id="sim-examples" class="shelf">${rows
   .filter((k) => c.counts[k])
   .sort((a, b) => Number(wrong(c, b)) - Number(wrong(c, a)))
   .map((k) => `<button data-sample="${k}">${labels[k]} örneği</button>`)
   .join("")}</div>
 <div id="sim-example" aria-live="polite"></div></section>`
  const method = `<details class="card"><summary>Nasıl doğruladık?</summary>
 <p>Eski kod geçici bir dizinde yeniden çalıştırıldı. Her senaryoda planın ve sıralı koşu girdilerinin SHA-256 özeti ile eski karar dizisi kontrol edildi. Her senaryoda ${n(draws)} yeni örneklem ürettik. Her biri iki yöntem ve tek bir yapay profil içeriyor. Kullanıcı verisi, gerçek model veya Jev çağrısı yok. Tüm deneylerde ham veriden ayrı hesaplanan karar ve ortalamalar motorla uyuştu. Bu kontrol aynı istatistik kurallarını izler. Gerçek etkiyle uyuşmayı ayrıca ölçtük.</p>
 <p>Kararın yanlış olması, motorun önceden belirlenen gerçek durumla çelişen bir iddiada bulunmasıdır. Ana karşılaştırmada payda seçili senaryodaki deney sayısıdır. Karar çıkmaması ayrı sayılır. Örnekler, o kararın ilk görüldüğü deneyden alınır.</p>
 <p>${c.rate ? "Başarılar her tekrar ve yöntem için bağımsız üretilir." : "Temel süre farklarının standart sapması 25 sn. Süre için eşleştirilmiş t aralığı kullanılır. Üç ölçüt için Bonferroni düzeltmesi uygulanır."} Oran farkları için sınırlı ortalama aralığı kullanılır. Pozitif değerler B lehinedir.</p>
 <p>${c.tested ? n(c.tested) + " deneyin " + n(c.missed) + " tanesinde en az bir aralık gerçek etkiyi dışarıda bıraktı. Aralık yanılgısı ile karar hatası ayrı ölçümlerdir." : "Bağımsızlık sorunu nedeniyle aralık hesaplanmadı."} Yanlış karar sıklığı için verilen %95 aralık, her senaryo için ayrı hesaplanan kesin binom aralığıdır. Bazı eşlenmiş senaryolar aynı rastgele sayıları paylaşır. Sonuçları tek bir genel doğruluk oranında birleştirmiyoruz.</p>
 <p>Süre için yeni motor, tek çağrı büyüklüğünde olası bir etkinin ortalamayı iki yönde de kaydırmasını sınar. Varsayımsal sıklık 1 − 0,05^(1/soru sayısı). Bu bir duyarlılık kontrolüdür. Oran kararları birer soru çıkarıldığında da korunmalıdır. Aynı hassas süre dizileri birkaç soru grubunda tekrarlanıyorsa karar durdurulur.</p>
 <small>Eski sürüm 28881f6 · Girdi özeti ${e(c.inputs.slice(0, 12))} · Tohum ${report.seed} · Python ${report.python} · NumPy ${report.numpy} · SciPy ${report.scipy} · Kod ${e(report.engine.slice(0, 12))}</small>
 <p><code>python -m evalcore.simulation --case ${c.key} --seed ${report.seed} --draws ${draws}</code></p>
 </details>`
  app.innerHTML = `<div id="sim">${title}<div class="sim-grid">${menu}<div class="stack">${overview}${details}${method}</div></div></div>`
  $("#sim-summary").onclick = () => {
    modal("Eski → Yeni · Deney sayıları", compareTable())
    $$("#dialog-body a").forEach((a) => (a.onclick = () => dlg.close()))
  }
  const show = (k) => {
    const ex = c.examples[k]
    $$("#sim-examples button").forEach((b) =>
      b.setAttribute("aria-pressed", String(b.dataset.sample === k)),
    )
    $("#sim-example").innerHTML =
      `<div class="row"><h3>Deney ${n(ex.index + 1)} · ${labels[k]}</h3>${pill(k === "uncertain" ? "Karar yok" : wrong(c, k) ? "Yanlış karar" : "Doğru karar")}</div>
    <p><b>Motorun gerekçesi</b> · ${e(ex.reason)} ${ex.events === null ? "" : "Bu örnekte seyrek olay " + ex.events + " kez görüldü."}</p>
    <div class="scroll report"><table><thead><tr><th>Ölçüm</th><th>Gerçek</th><th>Gözlenen</th><th>Güven aralığı</th></tr></thead><tbody>${ex.metrics.map((m, i) => `<tr><td>${e(m.title)} · ${e(m.unit)}</td><td>${fmt(c.truth[i])}</td><td>${fmt(m.effect)}</td><td>${m.interval ? m.interval.map(fmt).join(" … ") : "Hesaplanmadı"}</td></tr>`).join("")}</tbody></table></div>
    ${ex.metrics[0].tail ? `<p class="compact">Soru farklarının medyanı ${fmt(ex.metrics[0].tail.median)} sn. Bir çağrının süre sınırı ${n(ex.metrics[0].tail.timeout)} sn. Gözden kaçabilecek seyrek bir etkinin ortalamayı ±${fmt(ex.metrics[0].tail.seconds)} sn kaydırdığını varsaydık. Duyarlılık aralığı ${ex.metrics[0].tail.range.map(fmt).join(" … ")} sn. Bu varsayım gerçek bir olayın varlığını kanıtlamaz.</p>` : ""}
    ${ex.metrics[0].deletion_range && k === "benefit" ? `<p class="compact">En çok fayda gösteren tek soruyu çıkarınca alt sınır ${fmt(ex.metrics[0].deletion_range[0])} puana geliyor. Bu değer ${fmt(ex.metrics[0].margin)} puanlık eşiğin hâlâ üstünde.</p>` : ""}
    <small>Pozitif fark B lehine. Gerileme artışı negatif gösterilir.</small>
    <details><summary>Deneyi yeniden üret</summary><code>python -m evalcore.simulation --case ${c.key} --seed ${report.seed} --index ${ex.index}</code></details>`
  }
  const buttons = $$("#sim-examples button")
  buttons.forEach((b) => (b.onclick = () => show(b.dataset.sample)))
  show(buttons[0].dataset.sample)
  $("#sim-export").onclick = async () => {
    try {
      const data = await api("simulation", { replication, download: true })
      save(replication ? "simulation-check.json" : "simulation.json", data.text)
    } catch (error) {
      notify(error.message)
    }
  }
  const filter = $("#sim-filter")
  filter.checked = !!simulationView.onlyErrors
  const update = () => {
    simulationView.onlyErrors = filter.checked
    $$(".sim-items a").forEach((a) => (a.hidden = filter.checked && a.dataset.errors === "0"))
    if (filter.checked && !anyError(c) && risky.length)
      location.hash = "simulation/" + risky[0].key + suffix
  }
  filter.onchange = update
  if (!anyError(c)) filter.checked = false
  update()
  const selected = $(".sim-items [aria-current]")
  selected.parentElement.scrollTop = selected.offsetTop - 70
  window.scrollTo(0, 0)
}
