"use strict"
function validationView(data, key, tab) {
  const dev = key === "development",
    group = dev ? "development" : "fresh",
    report = data[group],
    totals = data.totals[group]
  const fmt = (x) => (x || 0).toLocaleString("tr-TR", { maximumFractionDigits: 2 })
  const pct = (x) => (x == null ? "—" : "%" + fmt(x * 100))
  const signed = (x) => (x > 0 ? "+" : "") + n(x)
  const diff = (v, k) => v.current[k] - v.old[k]
  const labels = {
    benefit: "Fayda",
    harm: "Zarar",
    uncertain: "Kanıt yetersiz",
    equivalent: "Eşdeğerlik",
    boundary: "Tam eşikte",
  }
  const names = { old: "V2", plain: "V3 · Aynı bilgi", current: "V3 · Tüm bilgiler" }
  const checks = {
    gain: "İki sette de doğru karar sayısı arttı",
    plain: "Ek süre bilgisi olmadan da her iki sette artış var",
    lower: "Doğru karar artışının %95 alt sınırı pozitif",
    observed: "Her senaryoda gözlenen yanlış karar oranı en fazla %1",
    upper: "Yeni senaryoların her birinde hata oranının üst sınırı %2’nin altında",
  }
  const card = (title, field, cls) =>
    `<div class="${cls}"><small>${title} · V2 → V3</small><b>${n(totals.old[field])} → ${n(totals.current[field])}</b><span>${signed(diff(totals, field))} deney</span></div>`
  const table = (
    values,
    cap,
  ) => `<div class="scroll report"><table class="validation-data"><thead><tr><th>Motor</th><th>Doğru</th><th>Yanlış</th><th>Karar yok</th><th>Kesin kararlarda hata</th></tr></thead>
  <tbody>${(cap ? ["old", "plain", "current"] : ["old", "current"])
    .map((k) => {
      const z = values[k],
        decisive = z.wrong + z.correct
      return `<tr><th>${k === "current" && !cap ? "V3" : names[k]}</th><td>${n(z.correct)}</td><td>${n(z.wrong)}</td><td>${n(z.held)}</td><td>${pct(decisive ? z.wrong / decisive : null)}</td></tr>`
    })
    .join("")}</tbody></table></div>`
  const pass = data.passed ? "Önceden seçilen ölçütler karşılandı" : "Bazı ölçütler karşılanmadı"
  const series = report.groups[tab === "check" && dev ? 1 : 0]
  const switched = dev
    ? `<div class="shelf">${link("validation/development", "40.000 deney", tab === "check" ? "button" : "button primary")}${link("validation/development/check", "20.000 deney", tab === "check" ? "button primary" : "button")}</div>`
    : ""
  const list = series.cases
  function showCase(c) {
    const fmtRange = (x) => (x.interval ? x.interval.map(fmt).join(" … ") : "Hesaplanmadı")
    const event = c.rate ? "başarı farkı" : "süre kazancı"
    const unit = c.rate ? "yüzde puan" : "sn"
    const versions = c.cap ? ["old", "plain", "current"] : ["old", "current"]
    const priority = (pair) => {
      const [before, after] = pair.split("-")
      if (after !== "uncertain" && after !== c.truth) return 2
      return Number(before !== after)
    }
    const pairs = Object.keys(c.pairs).sort((a, b) => priority(b) - priority(a))
    const changed = c.cap
      ? "Her yöntemde bir koşunun toplam süresi en fazla " +
        n(c.cap) +
        " sn. Bu sınırı, yapay veriyi üreten formül garanti ediyor. Aynı bilgi satırında V3’e bu sınır verilmedi."
      : c.rate && c.repeats === 1
        ? "V3, tek denemeli başarı oranlarında orta büyüklükteki farklara daha fazla ağırlık veren bir güven aralığı kullanıyor. Tek soru çıkarma kontrolü devam ediyor."
        : c.rate
          ? "Birden fazla tekrarın olduğu çalışmalarda iki motor aynı oran hesabını kullanır."
          : "Bağımsız bir üst sınır verilmedi. V3 seyrek gecikme korumasını sürdürüyor."
    modal(
      c.title,
      `<div class="stack"><small>${n(c.draws)} deney · ${n(c.n)} soru · ${n(c.repeats)} tekrar · Tohum ${series.seed}</small>
    <div class="hint soft">Gerçek ${event} ${fmt(c.effects[0])} ${unit}. ${!c.rate ? "Tam başarı kaybı " + fmt(-c.effects[1]) + " puan. " : ""}<b>${labels[c.truth]}</b>. ${c.truth === "boundary" ? "Kesin karar burada hata sayılır." : ""}</div>
    ${table(c, c.cap)}
    <p>${e(changed)}</p>
    ${!dev ? hint("V3 hata oranı " + pct(c.current.wrong / c.draws) + ". 16 senaryoyu birlikte hesaba katan üst sınır " + pct(c.current.upper) + ".", c.current.upper >= 0.02 ? "warn" : "soft") : ""}
    ${c.current.wrong ? hint("İlk örnekte V3’ün yanıldığı bir deneyi gösteriyoruz. Gözlenen farkı yukarıdaki gerçek değerle karşılaştır.", "warn") : ""}
    <label>Karar geçişi<select id="val-pair">${pairs
      .map(
        (pair) =>
          `<option value="${pair}">${pair
            .split("-")
            .map((x) => labels[x])
            .join(" → ")} · ${n(c.pairs[pair])} deney</option>`,
      )
      .join("")}</select></label>
    <div id="val-sample"></div></div>`,
    )
    const fill = () => {
      const ex = c.examples[$("#val-pair").value]
      $("#val-sample").innerHTML =
        `<h3>İlk örnek · Deney ${n(ex.index + 1)}</h3><p>Gözlenen ${event} ${fmt(ex.current.effect)} ${unit}.</p>${versions
          .map(
            (
              k,
            ) => `<div class="sim-change"><strong>${k === "current" && !c.cap ? "V3" : names[k]} · ${labels[ex[k].result]}</strong>
     <p>${e(ex[k].reason)}</p><small>Birincil ölçümün güven aralığı · ${fmtRange(ex[k])}</small></div>`,
          )
          .join("")}
     <small>Girdi özeti · ${e(c.inputs.slice(0, 16))}</small>`
    }
    $("#val-pair").onchange = fill
    fill()
  }
  app.innerHTML = `<section id="validation"><div class="row">
  <div>${head("Yapay deneyler · V2 ve V3", "Karar kalitesi", "Aynı deneyi iki motorla değerlendirdik. Doğru ve yanlış kararları, karar verilemeyenlerden ayrı saydık.")}</div>
  <button id="val-export">Tabloyu indir ↓</button></div>
  <div class="shelf val-tabs">${link("validation/fresh", "Yeni doğrulama · 16.000", dev ? "button" : "button primary")}${link("validation/development", "Önceki deneyler · 60.000", dev ? "button primary" : "button")}${link("simulation", "Arşiv · V1 ve V2")}</div>
  <section class="card">
    <div class="row"><h2>${dev ? "Geliştirmede kullanılan 20 senaryo" : "Daha önce kullanılmamış 16 senaryo"}</h2>${pill(n(totals.n) + " eşleştirilmiş deney")}</div>
    <div class="sim-counts">${card("Doğru", "correct", "good")}${card("Yanlış", "wrong", "bad")}${card("Karar yok", "held", "hold")}</div>
    <p>V3, V2’nin doğru karar veremediği <b>${n(totals.gained)}</b> deneyde doğru karar verdi. ${totals.lost ? "Daha önce doğru olan " + n(totals.lost) + " karar kaybedildi." : "V2’nin tüm doğru kararlarını korudu."}</p>
    ${
      dev
        ? hint(
            "İki serinin toplamı. Eski deneylerde toplam süreye ilişkin ek bilgi yok. İki saatlik çağrı sınırının yol açtığı temkinli süre kararları sürüyor.",
            "warn",
          )
        : hint(
            "Aynı bilgilerle " +
              signed(totals.plain.correct - totals.old.correct) +
              " doğru karar. Dört senaryoda önceden belgelenen toplam süre sınırı ayrıca " +
              signed(totals.current.correct - totals.plain.correct) +
              " doğru karar sağladı. Bu ikinci kazanım, sınırın doğruluğuna bağlı.",
          )
    }
    ${table(totals, !dev)}
    <small>Kesin kararlarda hata oranı, yanlış sayısının doğru ve yanlış kararların toplamına bölümüdür. Eşik kontrollerinde payda tüm deneylerdir.</small>
  ${dev ? "" : hint("Önceki 60.000 deneyde yanlış karar sayısı " + n(data.totals.development.old.wrong) + "’ten " + n(data.totals.development.current.wrong) + "’e yükseldi. Bu hataların tamamı başarı farkının tam eşikte olduğu senaryoda görüldü.", "warn")}
  </section>
  <details class="card val-checks"><summary>${pass} · ${Object.values(data.checks).filter(Boolean).length}/5</summary>
  ${Object.entries(data.checks)
    .map(([k, v]) => `<p>${v ? "✓" : "×"} ${checks[k]}</p>`)
    .join("")}
  <p>Yeni doğrulamada doğru karar artışının alt sınırı ${fmt(data.lower * 100)} yüzde puan. Senaryo başına en yüksek hata üst sınırı ${pct(data.upper)}. İlk değer eşleştirilmiş sonuçlar için Hoeffding sınırını, ikincisi 16 senaryo için düzeltilmiş tek yönlü kesin binom sınırını kullanır.</p>
  <p>Senaryolar ve kabul ölçütleri 815c4cb, motor a8ca6e3 sürümünde sonuçlar görülmeden sabitlendi. Bu yapay doğrulama proje içinde yapıldı. Sonuçlar gerçek araştırmalardaki hata oranını garanti etmez. İki veri kümesi birbirinden ayrı değerlendirilir.</p></details>
  <section class="card"><div class="row"><h2>Senaryo karşılaştırması</h2>${switched}</div>
  <div class="row"><small>Her satır ${n(series.draws)} deney · V2 → V3 · Gerekçeyi görmek için senaryoyu seç.</small><select aria-label="Senaryoları filtrele" id="val-filter"><option value="all">Tüm senaryolar</option><option value="errors">Hata görülenler</option><option value="extra">Belgeli süre sınırı</option><option value="increase">Doğru karar artanlar</option><option value="hold">V3 hiç karar vermedi</option></select></div>
  <div id="val-rows"></div></section></section>`
  const render = () => {
    const choice = $("#val-filter").value
    const selected = list.filter(
      (c) =>
        ({
          all: true,
          errors: c.current.wrong + c.old.wrong > 0,
          extra: c.cap > 0,
          increase: diff(c, "correct") > 0,
          hold: c.current.held === c.draws,
        })[choice],
    )
    const pair = (c, k) => n(c.old[k]) + " → " + n(c.current[k])
    $("#val-rows").innerHTML = selected.length
      ? `<div class="scroll report"><table class="validation-data"><thead><tr><th>Senaryo</th><th>Doğru</th><th>Yanlış</th><th>Karar yok</th></tr></thead><tbody>${selected.map((c) => `<tr><td><button data-pop="${e(c.key)}">${e(c.title)}${c.cap ? " · Belgeli" : ""}</button></td><td>${pair(c, "correct")}</td><td class="${c.current.wrong ? "val-error" : ""}">${pair(c, "wrong")}</td><td>${pair(c, "held")}</td></tr>`).join("")}</tbody></table></div>`
      : hint("Bu filtrede senaryo yok.")
    $$("[data-pop]").forEach(
      (b) => (b.onclick = () => showCase(list.find((x) => x.key === b.dataset.pop))),
    )
  }
  $("#val-filter").onchange = render
  render()
  $("#val-export").onclick = () => {
    const rows = [
      [
        "series",
        "scenario",
        "engine",
        "count",
        "correct",
        "wrong",
        "uncertain",
        "cap_seconds",
        "input_sha256",
      ],
    ]
    for (const g of report.groups)
      for (const c of g.cases)
        for (const k of Object.keys(names))
          rows.push([
            g.seed,
            c.key,
            k,
            c.draws,
            c[k].correct,
            c[k].wrong,
            c[k].held,
            k === "current" ? c.cap : 0,
            c.inputs,
          ])
    save("V2-V3-" + group + ".csv", rows.map((row) => row.join(",")).join("\n") + "\n")
  }
  window.scrollTo(0, 0)
  const target = list.find((c) => c.key === tab)
  if (target) showCase(target)
}
