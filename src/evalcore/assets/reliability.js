"use strict"
async function reliabilityView(study, detail, g) {
  const target = $("#reliability")
  let load = 0,
    mode = "",
    index = 0,
    report
  const fmt = (v) => v.toLocaleString("tr-TR", { maximumFractionDigits: 2 })
  const signed = (v) => (v > 0 ? "+" + fmt(v) : fmt(v))
  const percent = (v) => "%" + fmt(100 * v)
  const raw = (v, m) => (m.kind === "time" ? fmt(v) + " sn" : "%" + fmt(v))
  const signLabels = {
    benefit: "Anlamlı kazanç",
    safe: "Kayıp sınırı korundu",
    harm: "Kayıp sınırı aşıldı",
    uncertain: "Kanıt yetersiz",
    equivalent: "Eşdeğer",
    unset: "Eşik eksik",
  }
  const scenarios = {
    benefit: "Fayda",
    harm: "Hızlı ama zararlı",
    equivalent: "Eşdeğerlik",
    uncertain: "Belirsizlik",
  }
  const choice = (k, v) => `<button data-scenario="${k}" aria-pressed="${mode === k}">${v}</button>`
  const margin = (v, u) => (v == null ? "Seçilmedi" : fmt(v) + " " + u)
  function waiting(r) {
    const p = detail.plan,
      sdd = p.arms.some((x) => x.method === "sdd"),
      d = p.design
    const thresholds = sdd
      ? [
          ["Önemli süre farkı", d.minimum_seconds, "sn"],
          ["Kabul edilebilir tam başarı kaybı", d.max_success_loss_pp, "yüzde puan"],
          ["Kabul edilebilir gerileme artışı", d.max_regression_increase_pp, "yüzde puan"],
        ]
      : [["Önemli başarı farkı", p.minimum_gain_pp || null, "yüzde puan"]]
    const issues = []
    if (r.independent < r.minimum)
      issues.push(
        "Planda " +
          r.independent +
          " bağımsız vaka var. Bu projede karar için en az " +
          r.minimum +
          " vaka aranıyor. Aynı sorunun tekrarları bu sayıyı artırmaz.",
      )
    if (r.independent !== r.questions) issues.push("Aynı kaynaktan türetilmiş soruları gözden geçir.")
    if (d.runtime_bound)
      issues.push(
        "Toplam süre sınırı " +
          fmt(d.runtime_bound.seconds) +
          " sn. Dayanak · " +
          d.runtime_bound.evidence +
          ". Bir aşım bile kararı durdurur.",
      )
    if (r.missing.length) issues.push("Eksik eşikler · " + r.missing.join(", ") + ".")
    return `<div class="grid">
   <div class="stack"><section class="card"><div class="over">Araştırmam · ${e(r.study)}</div><h2 class="rel-title">Ana koşu bekleniyor</h2>
   <p>Planlanan ${n(r.runs)} ana koşu için henüz doğrulanmış sonuç yok. Yerel doğrulama ve pilot sonuçları bu karara katılmaz.</p>
   ${issues.map((t) => hint(t, "warn")).join("")}
   ${r.tail ? `<details class="section"><summary>Seyrek gecikme kontrolü</summary><p>Bir çağrının süre sınırı ${n(r.tail.timeout)} sn. Mevcut soru sayısıyla varsayımsal kayma ±${fmt(r.tail.seconds)} sn. Zaman sınırı büyüdükçe karar vermek zorlaşabilir. Bu bir duyarlılık kontrolüdür.</p>${d.minimum_seconds && d.minimum_seconds <= r.tail.seconds ? hint("Kayma pratik eşikten büyük veya ona eşit. Bu planda süre eşdeğerliği gösterilemez. Daha fazla bağımsız vaka planla.", "warn") : ""}</details>` : ""}
   <div class="actions">${link("study/" + study + "/plan", "Planlayıcıyı aç")}${link("revise/" + study, "Yeni sürüm hazırla")}</div></section>
   <section class="card"><h2>Kararı nasıl okuyacağım?</h2><p>Fayda, zarar ve eşdeğerlik için belirsizlik aralığının ilgili sınırları geçmesi gerekir. Aralık hem küçük hem büyük etkilerle uyumluysa karar veremeyiz.</p>
   <div class="actions">${choice("harm", "Hızlı ama zararlı örneğini incele →")}</div></section></div>
   <aside class="card"><h2>Bu sürümün eşikleri</h2>
   ${thresholds.map(([t, v, u]) => `<div class="step"><div><small>${t}</small><strong>${margin(v, u)}</strong></div></div>`).join("")}
   <p class="compact muted">Bu eşikleri yeni sürümde, pilot başlamadan önce belirle. Sonuç ekranı sınırları değiştirmez.</p></aside></div>`
  }
  function graph(m) {
    if (!m.interval) return ""
    const [lo, hi] = m.interval
    const limit = m.margin ?? 0
    const radius = 1.17 * Math.max(Math.abs(lo), Math.abs(hi), limit, 0.001)
    const pos = (v) => 50 + (50 * v) / radius
    const left = pos(-limit),
      right = pos(limit)
    const green = m.guard ? left : right
    const style =
      m.margin === null
        ? "#e7eeef"
        : `linear-gradient(90deg,#f8dfd9 ${left}%,#e4eaf7 ${left}%,#e4eaf7 ${green}%,#d8eee3 ${green}%)`
    return `<div class="rel-graph" role="img" aria-label="Aralık ${signed(lo)} ile ${signed(hi)}. Ortalama fark ${signed(m.effect)} ${m.unit}.">
      <div class="rel-track" style="background:${style}"><i class="rel-zero"></i>
      ${m.margin !== null ? `<i class="rel-limit" style="left:${left}%"></i>${m.guard ? "" : `<i class="rel-limit" style="left:${right}%"></i>`}` : ""}
      <i class="rel-line" style="left:${pos(lo)}%;width:${pos(hi) - pos(lo)}%"></i><i class="rel-point" style="left:${pos(m.effect)}%"></i></div>
      <div class="row"><small>− Kayıp</small><small>0</small><small>+ Kazanç</small></div></div>`
  }
  function estimate(m, r) {
    const key = m.verdict
    return `<section class="card rel-metric"><div class="row"><h3>${e(m.title)}</h3><span class="rel-flag ${key}">${signLabels[key]}</span></div>
   ${
     m.effect === null
       ? ""
       : `<div class="rel-value">${signed(m.effect)} <small>${m.unit}</small></div>
   <div class="compact">${m.a === m.b ? "İki ortalama aynı." : (m.kind === "regression" ? "Gerileme oranı" : m.kind === "time" ? "Toplam süre" : "Başarı oranı") + " " + fmt(Math.abs(m.b - m.a)) + " " + m.unit + (m.b > m.a ? " arttı." : " azaldı.")}</div>
   <small>${e(r.arms[0])} · ${raw(m.a, m)} &nbsp; ${e(r.arms[1])} · ${raw(m.b, m)}</small>
   ${graph(m)}
   ${m.interval ? `<strong class="compact">Aralık · ${signed(m.interval[0])} ile ${signed(m.interval[1])} ${m.unit}</strong>` : ""}
   <small>${m.guard ? "İzin verilen kayıp" : "Önemli fark"} · ${margin(m.margin, m.unit)}</small>`
   }
   <p>${e(m.reason)}</p>
   ${m.runtime_bound ? hint("Toplam süre üst sınırı " + fmt(m.runtime_bound.seconds) + " sn · " + m.runtime_bound.evidence) : ""}
   ${m.method === "bounded-single" ? hint("Her soru için tek deneme var. Oran aralığı bu plana göre hesaplandı.") : ""}
   ${m.tail ? `<div class="hint soft">Soru farklarının medyanı ${signed(m.tail.median)} sn. Tek çağrı büyüklüğünde seyrek bir etki için ±${fmt(m.tail.seconds)} sn kaymayı sınadık. Duyarlılık aralığı ${m.tail.range.map(signed).join(" … ")} sn.</div>` : ""}
   ${m.deletion_range ? `<small>Her defasında bir soru çıkarıldığında karar sınırları da kontrol edildi.</small>` : ""}
   <details><summary>Hesabı incele</summary><p class="compact">Fark · ${e(m.direction)}. ${{ time: "Hazırlık, ilk görev ve sonraki değişiklik süreleri birlikte sayılır.", preserved: "İlk teslimde ve değişiklik sonrasında tüm eski ve yeni kontrollerin geçmesi gerekir.", regression: "İlk teslimde geçen en az bir testin sonradan bozulduğu koşuların oranı. Burada düşüş olumludur.", success: "Doğrulanmış puan kartında geçen koşuların oranı." }[m.kind]}</p>
   ${
     m.interval
       ? `<p class="compact">${m.method === "paired-t" ? "Eşleştirilmiş t aralığı" : "Sınırlı ortalama aralığı"} · Düzeltilmiş p ${m.p_adjusted < 0.0001 ? "&lt; 0,0001" : "= " + m.p_adjusted.toLocaleString("tr-TR", { maximumFractionDigits: 5 })}</p>
   <small>p değeri sıfır farkı sınar. Pratik karar için güven aralığı ve eşik birlikte kullanılır.</small>`
       : ""
   }</details></section>`
  }
  function consistency(m, r) {
    if (!m.tasks) return ""
    const s = m.sensitivity
    const rows = m.tasks.slice().sort((a, b) => Math.abs(b.effect) - Math.abs(a.effect))
    return `<section class="card"><h2>Sonuç kaç soruda aynı yönde?</h2><p class="compact muted">${e(m.title)} · Her sorunun ağırlığı eşit. Tekrarlar önce kendi sorusu içinde ortalanır.</p>
   <div class="rel-counts">${[
     [m.positive, "#13785d", "İkinci yöntem lehine"],
     [m.ties, "#81929f", "Eşit"],
     [m.negative, "#b75b42", "İlk yöntem lehine"],
   ]
     .map(
       ([v, color, label]) =>
         `<span><i class="dot" style="background:${color}"></i> ${n(v)} ${label}</span>`,
     )
     .join("")}</div>
   <div class="rel-band"><i style="flex:${m.positive};background:#13785d"></i><i style="flex:${m.ties};background:#81929f"></i><i style="flex:${m.negative};background:#b75b42"></i></div>
   ${s ? hint("Her defasında bir soruyu çıkarınca ortalama fark " + signed(s.low) + " ile " + signed(s.high) + " " + m.unit + " arasında. En etkili soru " + s.task + ". " + (s.flips ? "Tek bir soru yönü değiştirebiliyor." : "Bu kontrol ortalama farkı inceler."), s.flips ? "warn" : "soft") : ""}
   <details><summary>Soru bazında tüm farklar</summary><div class="scroll report rel-table"><table><thead><tr><th>Soru</th><th>${e(r.arms[0])}</th><th>${e(r.arms[1])}</th><th>Fark</th></tr></thead>
   <tbody>${rows.map((t) => `<tr><td>${e(t.task)}</td><td>${raw(t.a, m)}</td><td>${raw(t.b, m)}</td><td>${signed(t.effect)} ${m.unit}</td></tr>`).join("")}</tbody></table></div></details></section>`
  }
  function results(r) {
    const p = r.profiles[index],
      m = p.metrics[0]
    return `<div class="stack">
    ${
      r.profiles.length > 1
        ? `<section class="card"><div class="row"><div><div class="over">Tüm profiller</div><h2>${e(r.label)}</h2></div>
    <label>İncelenen profil<select id="rel-profile">${r.profiles.map((pr, i) => `<option value="${i}" ${i === index ? "selected" : ""}>${e(pr.profile.join(" · "))}</option>`).join("")}</select></label></div><p>${e(r.reason)}</p></section>`
        : ""
    }
    <section class="rel-banner ${p.verdict}"><div class="over">${r.source === "synthetic" ? "Örnek model" : e(p.profile.join(" · "))}</div><h2>${e(p.label)}</h2><p>${e(p.reason)}</p>
    <p class="compact">${n(r.independent)} bağımsız vaka · ${r.repeats} tekrar · ${n(r.compared_runs)} karşılaştırılan koşu (tüm profiller)</p></section>
    <div class="row"><h2>Kararın dayanağı</h2><small>Pozitif fark ${e(r.arms[1])} lehine · Tüm aralıklar için güven düzeyi ${percent(1 - r.alpha)}</small></div>
    <div class="rel-metrics">${p.metrics.map((x) => estimate(x, r)).join("")}</div>
    <small>Koyu çizgi güven aralığı, nokta ortalama fark, kesikli çizgiler karar sınırlarıdır. Her grafiğin ölçeği kendi ölçütüne aittir.</small>
    ${r.source === "main" ? hint("Seyrek gecikmeler veya aynı kaynaktan gelen sorular yanıltıcı bir karar üretebilir. Yayımlamadan önce örneklemi ve soru ailelerini kontrol et.", "warn") : ""}
    ${consistency(m, r)}
    ${p.metrics
      .slice(1)
      .filter((x) => x.tasks)
      .map(
        (x) =>
          `<details class="card"><summary>${e(x.title)} · Soru bazında karşılaştır</summary>${consistency(x, r)}</details>`,
      )
      .join("")}
    <details class="card"><summary>Yöntem ve yorum sınırları</summary>
    <p>Önce her soru ve yöntem için tekrarların ortalaması alınır. Aynı sorunun iki yöntem arasındaki farkı bir gözlemdir. Farklı modellerin sonuçları ayrı tutulur.</p>
    <p>${n(r.comparisons)} karşılaştırma için Bonferroni düzeltmesi kullanılır. Eşdeğerlik için aralığın tamamı iki eşik arasında olmalıdır. Kalite ölçütlerinde alt uç izin verilen kaybın üstünde kalmalıdır.</p>
    <p>Soru ailelerinin bağımsız ve incelenen işleri temsil ettiği varsayılır. Süre için t yaklaşımı aşırı uç değerlere duyarlıdır. Belgelenmiş toplam süre sınırı varsa sınırlı ortalama aralığı kullanılır. Diğer sürelerde varsayımsal kayma bir çağrının süre sınırı × (1 − α^(1/bağımsız soru sayısı)) olarak hesaplanır. Süre aralığını iki yönde bu kadar genişletince yön değişirse karar ertelenir. Bu kontrol kayıp bir olayı tespit etmez. Oranlarda gözlenen fark sıfır olsa da belirsizlik vardır. Sonuçlar başka görev ve modellere doğrudan taşınamaz.</p>
    ${r.other_arms.length ? hint("Karara dahil edilmeyen ek yöntemler · " + r.other_arms.join(", ")) : ""}</details>
   </div>`
  }
  function render() {
    const r = report
    target.innerHTML = `<div class="row rel-header"><h2>İstatistiksel güvenilirlik</h2><div class="shelf">${choice("", "Araştırmam")}${choice(mode || "benefit", "Yapay örnekler")}${link("validation", "Motor ne zaman yanılıyor?")}</div></div>
   ${
     mode
       ? `<div class="hint warn rel-example"><strong>Yapay örnek · Araştırmana ait veri içermez.</strong><div class="shelf">${Object.entries(
           scenarios,
         )
           .map(([k, v]) => choice(k, v))
           .join("")}</div></div>`
       : ""
   }
   ${r.error ? hint(r.error, "danger") : r.source === "waiting" ? waiting(r) : results(r)}
   ${r.source === "main" ? `<div class="actions section">${btn("Karar raporunu aç", "file", "main/GUVENILIRLIK.md")}${btn("Analiz verisini aç", "file", "main/reliability.json")}</div>` : ""}`
    for (const b of target.querySelectorAll("[data-scenario]"))
      b.onclick = () => show(b.dataset.scenario)
    const select = $("#rel-profile")
    if (select)
      select.onchange = () => {
        index = Number(select.value)
        render()
      }
  }
  async function show(scenario) {
    const rev = ++load
    target.innerHTML = hint("Ölçümler kontrol ediliyor…")
    try {
      const r = await api("reliability", scenario ? { id: study, example: scenario } : { id: study })
      if (g !== generation || rev !== load) return
      report = r
    } catch (err) {
      if (g !== generation || rev !== load) return
      report = { error: detail.error || err.message }
    }
    index = 0
    mode = scenario
    render()
  }
  await show("")
}
