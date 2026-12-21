"use strict"

const usd = (v) =>
  v == null
    ? "—"
    : v > 0 && v < 0.000001
      ? "<0,000001 $"
      : Number(v).toLocaleString("tr-TR", {
          style: "currency",
          currency: "USD",
          maximumFractionDigits: 6,
        })
const spendNote = (b) =>
  [
    b.cap == null ? "Parasal sınır etkin değil" : "Etkin sınır " + usd(b.cap),
    (b.unknown || b.pending ? "Bilinen kısım " : "Kullanım ") + usd(b.spent),
    b.regular != null ? "Normal adımlara kalan " + usd(b.regular) : "",
    b.pending ? n(b.pending) + " sonuçlanmamış istek" : "",
    b.unknown ? n(b.unknown) + " tutarı bilinmeyen istek" : "",
  ]
    .filter(Boolean)
    .join(" · ")

async function costsView(root, id, plan) {
  root.className = "allocation"
  root.innerHTML = hint("Fiyatlar ve pilot kayıtları kontrol ediliyor…")
  let first
  try {
    first = await api("costs", { id })
  } catch (err) {
    root.innerHTML = hint(err.message, "danger")
    return
  }
  if (!root.isConnected) return
  const s = first.scenario
  const keys = ["input", "cache_write", "cache_read", "output"]
  const labels = ["Giriş", "Önbelleğe yazma", "Önbellekten okuma", "Çıkış"]
  const field = (label, k, v, step = "0.000001", max = 1000000) =>
    input(
      label,
      k,
      v ?? "",
      "",
      "number",
      `min="0" max="${max}" step="${step}" placeholder="Bilinmiyor"`,
    )
  const group = (prefix, obj, token = false) =>
    `<div class="two">${keys.map((k, j) => field(labels[j], prefix + k, obj?.[k], token ? "1" : "0.000001", token ? 1000000000 : 1000000)).join("")}</div>`
  const profile = (i) => plan.profiles[i].id + " · " + plan.profiles[i].effort
  const models = Object.keys(s.rates)
  root.innerHTML = `<div class="budget-layout">
   <section class="card fields budget-controls">
   <div class="row"><h2>Maliyet ayarları</h2><button type="button" class="quiet" data-reset>Sıfırla</button></div>
   <small>USD · Kayıtlı plan · v${plan.revision}. Sınırı boş bırakırsan parasal kontrol kapalı kalır. Boş alanlar bilinmeyen tutarları gösterir. Fiyatları sağlayıcının tarifesinden doğrula.</small>
   <h3>Model oturumu ve kota</h3>
   <label class="row"><input type="checkbox" name="subscription_only" ${s.subscription_only ? "checked" : ""} ${first.locked ? "disabled" : ""}>Yalnızca abonelik oturumuyla çalıştır</label>
   <small>Claude ve Codex için API anahtarıyla çalışmayı engeller. Jev ayrı ücretlendirilir. Ek kredi kullanımını sağlayıcı hesabından kontrol et. Bu seçim kapalıysa yapılandırılmış oturum kullanılır.</small>
   <label class="row"><input type="checkbox" name="auto_wait" ${s.auto_wait ? "checked" : ""} ${first.locked ? "disabled" : ""}>Kota dolunca otomatik bekle</label>
   <small>Sağlayıcı kota reddi bildirirse aynı koşu temiz ortamda yeniden denenir. Bekleme haftalık yenilenmeye kadar sürebilir. Kapalıysa kota reddinde ilgili kuyruk durur.</small>
   <h3>USD sınırı</h3>
   <div class="two">${field("Toplam sınır ($)", "cap", s.cap)}${field("Tekrar payı (%)", "reserve", s.reserve, "1", 90)}</div>
   ${field("Her ajan adımı için ayrılacak tutar ($)", "step_hold", s.step_hold)}
   <small>Adım başlamadan önce bu tutar kadar yer aranır. Sınır etkinse adımlar sırayla çalışır. Tek adım daha fazla tüketebilir. Sonraki adımda kalan tutar yeniden kontrol edilir.</small>
   ${plan.judge ? `<h3>Jev · ${e(plan.judge)}</h3>
   <small>Tek fiyat türü seç. Token ile ücretlendiriliyorsa sabit fiyatı boş bırak. İstek tahmini, sınır etkinse çağrı öncesi ayrılan payı belirler. Gerçek tüketim yanıttan okunur ve bu payı aşabilir.</small>
   <div class="two">${field("Milyon girdi tokenı ($)", "jev_input_per_mtok", s.jev_input_per_mtok)}${field("Girdi tokenı / istek", "jev_input_tokens", s.jev_input_tokens, "1", 1000000000)}</div>
   ${field("Sabit fiyat ($ / istek)", "jev", s.jev)}` : hint("Jev kapalı · 0 istek · $0")}
   <h3>Model fiyatları</h3><small>Bir milyon token başına USD. Fiyat listesi çevrimdışıdır.</small>
   ${models.map((m, i) => `<details ${Object.values(s.rates[m]).includes(null) ? "open" : ""}><summary>${e(m)}</summary>${group("r" + i, s.rates[m])}</details>`).join("")}
   <h3>Adım başına token</h3>
   <small>Onaylı pilot yoksa her profil için bir ajan adımının ortalama kullanımını gir. Girişe önbelleği katma. Kullanılmayan alana 0 yaz.</small>
   ${plan.profiles.map((p, i) => `<details><summary>${e(profile(i))}</summary>${group("u" + i, s.usage[i], true)}</details>`).join("")}
   ${first.locked ? hint("Bu sürüm kilitli. Yalnızca senaryo hesaplayabilirsin.") : `<small>Kaydetmek bu sürümün çalışma seçeneklerini, fiyatlarını ve varsa sınırını değiştirir. Kaydettikten sonra yerel doğrulamayı çalıştır. Canlı işlem başlamaz.</small><button type="button" data-store class="primary">Ayarları bu sürüme kaydet</button>`}
   <div data-feedback role="status"></div>
   </section>
   <div class="stack budget-result"><div class="stack" aria-live="polite" data-estimate></div>
   <section class="card fields"><h2>Abonelik ve fatura</h2>
   <p>API eşdeğeri, token tüketimini birim fiyatlarla gösterir. Abonelik kotası ve sağlayıcının tahsil ettiği tutar ayrıca doğrulanır.</p>
   <div class="two">${field("Abonelik payı ($)", "subscription", null)}${field("Doğrulanmış fatura ($)", "invoice", null)}</div>
   <small>İsteğe bağlı karşılaştırma alanları. Yalnızca indirilen dosyaya eklenir. Tahmine veya sınıra katılmaz.</small>
   <button data-export type="button">Maliyet dökümünü indir · JSON</button></section></div></div>`
  const controls = root.querySelector(".budget-controls"),
    panel = root.querySelector("[data-estimate]"),
    feedback = root.querySelector("[data-feedback]"),
    exportBtn = root.querySelector("[data-export]"),
    storeBtn = root.querySelector("[data-store]")
  const value = (k) => {
    const f = root.querySelector(`[name="${k}"]`)
    if (!f.checkValidity())
      throw Error("Geçersiz değer · " + f.closest("label").firstChild.textContent)
    return f.value === "" ? null : f.valueAsNumber
  }
  const readGroup = (prefix) => Object.fromEntries(keys.map((k) => [k, value(prefix + k)]))
  function scenario() {
    return {
      version: 1,
      subscription_only: controls.querySelector("[name=subscription_only]").checked,
      auto_wait: controls.querySelector("[name=auto_wait]").checked,
      cap: value("cap"),
      step_hold: value("step_hold"),
      reserve: value("reserve") ?? 0,
      jev: plan.judge ? value("jev") : null,
      jev_input_per_mtok: plan.judge ? value("jev_input_per_mtok") : null,
      jev_input_tokens: plan.judge ? value("jev_input_tokens") : null,
      rates: Object.fromEntries(models.map((m, i) => [m, readGroup("r" + i)])),
      usage: plan.profiles.map((_, i) => {
        const u = readGroup("u" + i)
        if (Object.values(u).every((x) => x == null)) return null
        if (Object.values(u).includes(null))
          throw Error(profile(i) + " için dört token alanını doldur. Kullanılmayan alana 0 yaz.")
        return u
      }),
    }
  }
  let latest,
    timer,
    seq = 0
  function draw(r) {
    latest = r
    exportBtn.disabled = false
    const { actual: b, estimate: a, scenario: c } = r
    const estimateAmount = v => !v.complete && !v.mean ? "Hesaplanamıyor"
      : usd(v.mean) + (v.complete ? "" : " · kısmi")
    const metric = (name, val) => `<div><small>${name}</small><b>${val}</b></div>`
    const stage = { anchors: "Kontrol örnekleri", pilot: "Pilot", main: "Ana koşu" }
    const missing = [
      ...models.filter((m) => Object.values(c.rates[m]).includes(null)),
      ...(plan.judge && c.jev == null && c.jev_input_per_mtok == null ? [plan.judge] : []),
    ]
    const observed = a.rows.some((x) => x.source === "pilot")
    const over = c.cap != null && a.with_reserve != null && a.with_reserve > c.cap
    panel.innerHTML = `<section class="card">
    <div class="row"><div class="over">API eşdeğeri ve Jev</div>${pill(r.key !== r.preview ? "Kaydedilmemiş senaryo" : r.saved ? "Kayıtlı ayarlar" : "Başlangıç ayarları")}</div>
    <h2>${a.total.complete ? "Planın tahmini maliyeti" : !a.total.mean ? "Tahmin için veri gerekiyor" : "Kısmi maliyet tahmini"}</h2>
    <div class="budget-nums">${metric("Toplam", estimateAmount(a.total))}${metric("Yedek dahil", usd(a.with_reserve))}${metric("Senaryo sınırı", usd(c.cap))}</div>
    ${missing.length ? hint("Eksik fiyat · " + missing.join(", "), "warn") : ""}
    ${c.jev_input_per_mtok != null && c.jev_input_tokens == null ? hint("Jev tutarı için istek başına ortalama girdi tokenı tahmini gerekiyor.") : ""}
    ${a.rows.some((x) => x.source === "unknown") ? hint(c.subscription_only
      ? "Abonelik kotası kullanılır. USD karşılığını tahmin etmek istersen adım başına token miktarını gir."
      : "Tahmin için her modelin fiyatını ve adım başına token miktarını gir. Yalnızca abonelik kullanıyorsan oturum seçeneğini işaretle.") : ""}
    ${over ? hint("Yedek dahil tahmin sınırı " + usd(a.with_reserve - c.cap) + " aşıyor.", "warn") : ""}
    ${observed ? `<p>Onaylı pilotta her profil ve yöntem için gözlenen en düşük ve en yüksek koşu maliyetlerini plana uyguladık. ${a.total.complete ? usd(a.total.low) + " – " + usd(a.total.high) + "." : ""} Bu aralık istatistiksel güven aralığı değildir.</p>` : ""}
    ${budgetTable(
      ["Aşama", "Jev isteği", "Jev tutarı", "Model + Jev"],
      Object.entries(a.phases).map(([k, v]) => [
        false,
        stage[k],
        n(v.requests),
        usd(v.jev),
        estimateAmount(v),
      ]),
    )}
    <small>${c.reserve ? "Bütçenin %" + c.reserve + " kadarı yeniden denemelere ayrılır." : "Yeniden denemeler için pay ayrılmadı."} Tahmin tüm planı kapsar. Geçmiş harcamayı tekrar ekleme.</small>
    </section>
    <section class="card"><h2>Kayıtlı harcama</h2>
    ${hint(spendNote(b), b.cap == null || b.unknown || b.pending ? "warn" : "soft")}
    ${
      b.rows.length
        ? budgetTable(
            ["Aşama", "Model", "İstek", "Tekrar", "Tutar"],
            b.rows.map((x) => [
              false,
              stage[x.phase],
              e(x.name),
              n(x.calls),
              n(x.retries),
              usd(x.usd) + (x.unknown || x.pending ? " · eksik" : ""),
            ]),
          )
        : "<p>Bu sürüm için henüz ücretli istek kaydı yok.</p>"
    }
    ${b.cap != null ? `<p>Bekleyen pay ${usd(b.held)} · Tekrarlar dahil kalan ${usd(b.remaining)}.</p>` : ""}
    <small>Sınır etkinse tutarı bilinmeyen veya yarım kalmış bir çağrı yeni işlemleri durdurur. CLI içindeki istekler adım bitince ölçülür. Kesin fatura üst sınırı için sağlayıcı ayarlarını kontrol et.</small>
    </section>
    <section class="card"><h2>Model ve yöntem dağılımı</h2><small>${plan.task_ids.length} soru · ${plan.pilot_repeats} pilot ve ${plan.main_repeats} ana tekrar · ${plan.arms.map((a) => e(a.id + " · " + a.description)).join(" / ")}</small>
    ${budgetTable(
      ["Profil", "Yöntem", "Adım / koşu", "Pilot", "Ana koşu", "Kaynak"],
      a.rows.map((x) => [
        false,
        e(profile(x.profile)),
        e(x.arm),
        x.steps,
        usd(x.pilot),
        usd(x.main),
        { pilot: "Pilot", manual: "Varsayım", unknown: "—" }[x.source],
      ]),
    )}
    <details><summary>Koşu başına ortalama tüketim</summary>
    ${budgetTable(
      ["Profil", "Yöntem", ...labels, "Saniye"],
      a.rows.map((x) => [
        false,
        e(profile(x.profile)),
        e(x.arm),
        ...keys.map((k) => (x.usage ? n(x.usage[k]) : "—")),
        x.seconds == null ? "—" : n(x.seconds),
      ]),
    )}
    </details><small>Model tablolarına Jev dahil değildir. Senaryo kimliği · ${e(r.preview.slice(0, 12))}</small></section>`
  }
  controls.oninput = () => {
    const request = ++seq
    clearTimeout(timer)
    feedback.innerHTML = ""
    exportBtn.disabled = true
    panel.innerHTML = hint("Hesaplanıyor…")
    timer = setTimeout(async () => {
      try {
        const r = await api("costs", { id, scenario: scenario() })
        if (seq === request && root.isConnected) draw(r)
      } catch (err) {
        if (seq === request) panel.innerHTML = hint(err.message, "warn")
      }
    }, 250)
  }
  if (storeBtn)
    storeBtn.onclick = async () => {
      try {
        const cfg = scenario()
        ++seq
        clearTimeout(timer)
        controls.querySelectorAll("button,input").forEach((f) => (f.disabled = true))
        const r = await api("save_costs", { id, scenario: cfg, key: first.key, confirm: "KAYDET" })
        if (!root.isConnected) return
        first = r
        draw(r)
        feedback.innerHTML = hint("Kaydedildi. Pilot hazırlığına dönüp yerel doğrulamayı başlat.") +
          link("study/" + id, "Pilot hazırlığına dön →")
      } catch (err) {
        feedback.innerHTML = hint(err.message, "danger")
      } finally {
        controls.querySelectorAll("button,input").forEach((f) => (f.disabled = false))
      }
    }
  controls.querySelector("[data-reset]").onclick = () => {
    ++seq
    clearTimeout(timer)
    costsView(root, id, plan)
  }
  exportBtn.onclick = () => {
    try {
      save(
        "maliyet-v" + plan.revision + ".json",
        JSON.stringify(
          {
            ...latest,
            revision: plan.revision,
            questions: plan.task_ids.length,
            pilot_scope: plan.pilot_scope || "full",
            pilot_repeats: plan.pilot_repeats,
            main_repeats: plan.main_repeats,
            profiles: plan.profiles,
            judge: plan.judge,
            subscription_usd: value("subscription"),
            invoice_usd: value("invoice"),
          },
          null,
          2,
        ),
      )
    } catch (err) {
      notify(err.message)
    }
  }
  draw(first)
}
