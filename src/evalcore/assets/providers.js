"use strict"

function providerName(key) {
  return { claude: "Claude Code", codex: "Codex", gemini: "Gemini CLI · deneysel" }[key] || key
}
function profileFields(m) {
  const meta = library.profiles[m.provider],
    models = Object.keys(meta.models),
    known = models.includes(m.id),
    preset = known,
    choices = known ? meta.models[m.id] : meta.efforts,
    effort = m.effort ?? (choices.includes("medium") ? "medium" : choices[0])
  return `<div class="row"><b>Model profili</b>${btn("Kaldır", "remove", "", "quiet")}</div>
  <div class="two">${select(
    "Sağlayıcı",
    "provider",
    library.providers.map((k) => [k, providerName(k)]),
    m.provider,
  )}
  ${select("Katalog", "preset", [...models.map((k) => [k, k]), ["", "Özel kimlik gir"]], preset ? m.id : "")}</div>
  <div class="two">
  ${input("Model kimliği", "model", m.id, "", "text", preset ? "required readonly" : "required maxlength=160")}
  <div class="level">${effortSelect(choices, effort)}</div></div>
  <small class="match">${profileNote(m.provider, known)}</small>`
}
function effortSelect(choices, effort) {
  if (!choices.length) return input("Efor", "effort", effort)
  const options = choices.map((k) => [k, k === "default" ? "Varsayılan (default)" : k])
  if (!choices.includes(effort)) options.unshift([effort, effort + " · uyumsuz"])
  return select("Efor", "effort", options, effort)
}
function profileNote(provider, known) {
  return (
    (known
      ? "Katalogdaki efor seçenekleri gösteriliyor."
      : "Özel modelin efor desteği doğrulanmadı.") +
    (provider === "gemini"
      ? " Gemini’ye efor parametresi gönderilmez. Ayrı API anahtarı gerekir."
      : "")
  )
}
function updateProfile(target) {
  const row = target.closest(".model")
  if (!row) return
  const provider = row.querySelector("[name=provider]").value,
    meta = library.profiles[provider],
    models = Object.keys(meta.models)
  if (["provider", "preset"].includes(target.name)) {
    const id = target.name === "provider" ? models[0] || "" : target.value
    row.innerHTML = profileFields({ provider, id })
    if (!id) row.querySelector("[name=model]").focus()
    else row.querySelector("[name=" + target.name + "]").focus()
  } else if (target.name === "model") {
    const id = target.value.trim(),
      known = models.includes(id),
      levels = known ? meta.models[id] : meta.efforts
    row.querySelector(".match").textContent = profileNote(provider, known)
    row.querySelector(".level").innerHTML = effortSelect(
      levels,
      row.querySelector("[name=effort]").value,
    )
  }
}

async function providersView(root, key) {
  root.innerHTML = hint(
    "Docker imajı, CLI sürümleri ve Docker kimlik alanlarının varlığı yerelde denetleniyor…",
  )
  let data
  try {
    data = await api("providers", { id: key })
  } catch (err) {
    root.innerHTML = hint(err.message, "danger")
    return
  }
  if (!root.isConnected) return
  const jevPrice = data.jev_input_per_mtok ?? data.jev
  const jevUnit = data.jev_input_per_mtok == null ? "istek başına" : "milyon girdi tokenı başına"
  const cliLabels = { present: "Kurulu", missing: "Bulunamadı", unknown: "Denetlenemedi" },
    authLabels = {
      not_found: "Alan bulunamadı",
      invalid: "Alan adı geçersiz",
      registered: "Alan kayıtlı · oturum sınanmadı",
      unknown: "Denetlenemedi",
    },
    rates = {
      input: "girdi",
      cache_write: "önbelleğe yazma",
      cache_read: "önbellekten okuma",
      output: "çıktı",
    },
    complete = data.profiles.filter((p) => !p.missing.length).length,
    providers = Object.entries(data.providers),
    present = providers.filter(([, v]) => v.cli === "present" && v.volume === "registered").length
  root.innerHTML = `<section class="card">
   <div class="row"><h2>Model ve sağlayıcı kontrolü</h2>${pill("Çevrimdışı")}</div>
   <p>Hesap erişimi doğrulanmadı. Yalnızca Docker’da kimlik alanı kaydı aranır. İçeriğine erişilmez ve model çağrılmaz. Modelin hesabına açık olduğu ve seçtiğin eforun uygulandığı ayrıca doğrulanmalı.</p>
   <div class="metrics"><div><b>${present} / ${providers.length}</b><small>CLI ve kimlik alanı mevcut</small></div>
   <div><b>${complete} / ${data.profiles.length}</b><small>Fiyatları tam profil</small></div>
   <div><b>${!data.judge ? "Kapalı" : jevPrice == null ? "Eksik" : usd(jevPrice)}</b><small>Jev · ${jevUnit}</small></div></div></section>
   ${data.issue ? hint(data.issue, "danger") : ""}
   <div class="grid"><div class="stack">
   <section class="card fields"><h2>Seçilen profiller</h2>
   ${data.profiles
     .map(
       (
         p,
       ) => `<div class="choice fields"><div class="row"><h3>${e(p.id)}</h3>${pill(providerName(p.provider))}</div>
     <div>Efor · <b>${e(p.effort)}</b><small>${p.known ? "Katalog" : "Özel kimlik · model desteği doğrulanmadı"} · ${e(p.efforts.join(" / "))}</small></div>
     <small>${p.observed ? n(p.observed) + " tamamlanmış pilot koşusunda bu model kimliği kaydedildi." : "Bu sürümün pilotunda model kimliği henüz doğrulanmadı."}</small>
     ${p.error ? hint(p.error, "danger") : ""}
     ${p.missing.length ? hint("Eksik birim fiyatlar · " + p.missing.map((k) => rates[k]).join(", "), "warn") : hint("Dört birim fiyat da girilmiş.")}
     <small>${p.usage ? "Elle girilen kullanım varsayımı var." : "Elle girilen kullanım varsayımı yok."}</small>
     </div>`,
     )
     .join("")}
   ${link("revise/" + key, "Profilleri yeni sürümde düzenle")}</section>
   </div><div class="stack">
   <section class="card fields"><h2>Yerel kurulum</h2>
   ${data.image ? `<small>Docker · ${e(data.image.slice(0, 19))}</small>` : hint("Docker veya çalışma imajı bulunamadı.", "warn")}
   ${providers
     .map(
       ([k, v]) => `<div class="choice"><h3>${e(providerName(k))}</h3>
   <div>CLI · ${e(v.version || cliLabels[v.cli])}</div>
   <div>Kimlik · ${e(authLabels[v.volume])}</div>
   ${v.cli !== "present" ? "<small>Çalışma imajında CLI kurulumunu kontrol et.</small>" : v.volume !== "registered" ? `<small>Gerekirse çalışma dizininde terminalden oturum aç.</small><code>criterialoop docker-login --provider ${e(k)}</code>` : ""}
   </div>`,
     )
     .join("")}
   ${data.providers.gemini ? hint("Gemini CLI deneysel. Yalnızca güvenilir görevlerde ve kısıtlı bir anahtarla kullan. Oturum devamı yalnızca ağsız, sentetik yanıtlarla sınandı.", "warn") : ""}
   </section>
   <section class="card fields"><h2>Harcama kontrolü</h2>
   <div>${e(data.judge || "Jev")} · ${!data.judge ? "Kapalı" : jevPrice == null ? "Fiyat eksik" : usd(jevPrice) + " · " + jevUnit}</div>
   <div>${data.cap == null ? "USD sınırı etkin değil." : "Etkin sınır · " + usd(data.cap)}</div>
   <small>${data.saved ? "Bu sürüme kaydedilen ayarlar" : "Yerel fiyat listesi"} kullanıldı. Fiyatların güncelliğini kontrol et. Eksikler sıfır kabul edilmez.</small>
   ${link("study/" + key + "/costs", "Maliyeti incele", "button primary")}
   </section></div></div>`
}
