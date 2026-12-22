"use strict"

function historyStatus(state) {
  if (!state || state.action === "blocked") return "Kanıtlar okunamadı · Kayıtları incele"
  if (state.action === "done") return "8 adım tamamlandı · Nihai sonucu incele"
  const step = studyStep(state)
  return (step - 1) + ". adım tamamlandı · " + wizardSteps[step - 1][0] + " · " +
    (state.needs_costs ? "Maliyet bilgilerini tamamla" : names[state.action])
}

function historyPage(data) {
  const tile = (x, restored) => {
    const state = restored ? x : data.local[x.id]
    return `<a class="tile" href="#${restored ? "snapshot" : "study"}/${e(x.id)}">
      <div class="row"><h3>${e(x.title)}</h3>${pill("v" + x.version)}</div>
      <small>${e(x.name)} · ${restored ? "Yedek · " + x.id.slice(0, 8) : "Yerel çalışma"}</small>
      <p>${e(restored ? "Kayıt anında · " + historyStatus(state) : historyStatus(state))}</p></a>`
  }
  return head("Çalışma alanı", "Geçmiş araştırmalar", "Taslaklarına ve kayıtlı sürümlerine bu cihazda devam et.") +
    link("settings", "Yedekleme ayarları") +
    (library.drafts.length ? `<h2 class="section">Taslaklar</h2><div class="cols">${library.drafts.map((p,i) =>
      link("draft/" + library.draft_ids[i], (p.topic || "İsimsiz taslak") + " · v" + p.revision +
      " · " + (p.wizard_step || 1) + ". adımdan devam et · " + library.draft_ids[i].slice(5,13), "tile")).join("")}</div>` : "") +
    `<h2 class="section">Yerel sürümler</h2><div class="cols">${library.items.slice().reverse().map(x =>
      x.error ? hint(x.title + " · Plan okunamadı", "warn") : tile(x, false)).join("") || hint("Henüz kayıtlı araştırma sürümü yok.")}</div>` +
    (data.restored.length ? `<h2 class="section">Yedekten gelen geçmiş</h2>
      <p>Salt okunur. Özgün koşu kanıtları ve çalıştırma izinleri bu kayıtlara dahil değil.</p>
      <div class="cols">${data.restored.map(x => tile(x, true)).join("")}</div>` : "") +
    (library.archives.length ? archiveTiles() : "")
}

function snapshotPage(record, key) {
  const p = record.plan
  return link("history", "← Geçmiş") + head("Yedek · Salt okunur", p.topic, p.name + " · v" + p.revision) +
    hint("Özgün kanıtlar taşınmadı. Bu sonuçlar yeniden doğrulanmadı. Kayıtlı kararlar yeni bir işleme izin vermez.", "warn") +
    `<div class="stack section"><section class="card"><h2>Plan ve son durum</h2><p>${e(p.hypothesis)}</p>
      <p>${e(historyStatus(record))}</p>${link("copy/" + key, "Yeni taslak aç", "button primary")}
      <details class="section"><summary>Plan, görevler ve kayıtlı ayarlar</summary>
      <pre>${e(JSON.stringify({plan:p, görevler:record.prompts, ayarlar:record.settings, bütçe:record.allocation},null,2))}</pre></details></section>
      <section class="card"><h2>Kalibrasyon kararları</h2>${record.decisions.map(d =>
        `<p><b>${e(d.task)} · ${e(decisions[d.action])}</b> · ${e(d.reason)}</p><small>${e(d.reviewer)} · ${e(d.utc)}</small>`).join("") || hint("Kayıtlı karar yok.")}</section>
      ${["pilot","main"].map(k => {
        const r = record[k]
        return `<section class="card"><h2>${phase(k)}</h2><p>${n(r.runs)} koşu kaydı · ${n(r.errors)} altyapı hatası</p>
          ${r.assessments.map(a => `<p>${a.decision === "pass" ? "Geçti" : "Kaldı"} · ${e(a.note)}</p>`).join("")}
          ${Object.entries(r.reports).map(([name, text]) =>
            `<details><summary>${e(name)}</summary><div class="report">${renderText(text)}</div></details>`).join("") || hint("Kayıtlı rapor yok.")}</section>`
      }).join("")}</div>`
}

function settingsPage() {
  return head("Ayarlar", "Yerel kayıt ve yedekleme",
    browserMode ? "Veriler bu tarayıcıda saklanır. Tarayıcı verilerini temizlemeden önce yedek al." : "Veriler Studio’nun çalıştığı cihazdaki çalışma klasöründe saklanır. Klasöre erişen herkes aynı geçmişi görebilir.") +
    `<section class="card fields section"><h2>Dosya yedeği</h2>
    <p>${browserMode ? "Tarayıcı verilerini silersen kayıtlarını kaybedersin. Yerel Studio’ya veya başka cihaza aktarmak için yedeği indir." : "Çalışma klasörünü silersen yerel kayıtlarını kaybedersin. Başka cihaza geçmeden önce yedeği indir."}</p>
    <p>Dosyada bu klasördeki taslaklar, vaka tanımları, planlar, kararlar, sonuç özetleri ve raporlar bulunur. Özel araştırma içeriği taşıyabilir.</p>
    ${hint("Ham koşu kanıtları, oturumlar, anahtarlar, harcama izinleri, harici çalışmalar ve özel görev paketleri taşınmaz. Geçmiş sonuçları salt okunur açılır. İçe aktarılan vakaları yeniden doğrulaman gerekir.")}
    <div class="actions"><button type="button" id="backup" class="primary">Yedeği indir</button>
    <button type="button" id="restore">Yedekten geri yükle</button>
    <input type="file" hidden id="backup-file" accept=".json,application/json"></div>
    <small>Studio JSON dosyası · En fazla 32 MB. Geri yüklemeden önce içeriğin özetini göreceksin.</small></section>` + (browserMode ? window.studioLegacyControls() : "")
}

function bindBackup() {
  if (browserMode && $("#legacy-import")) window.bindStudioLegacy()
  const file = $("#backup-file")
  $("#backup").onclick = async () => {
    try {
      const {text} = await api("backup")
      save("evalcore-" + new Date().toISOString().slice(0,10) + ".json", text)
    } catch (err) { notify(err.message) }
  }
  $("#restore").onclick = () => file.click()
  file.onchange = async () => {
    const selected = file.files[0]
    file.value = ""
    if (!selected) return
    if (selected.size > 32 * 1024 * 1024) return notify("Yedek 32 MB sınırını aşıyor.")
    try {
      const text = await selected.text()
      const result = await api("preview-restore", {text})
      if (!file.isConnected) return
      const {studies, cases, drafts} = result.new
      const copy = result.conflicts > 0
      const count = studies + cases + drafts
      modal("Yedek önizlemesi", `<div class="fields">
        <p>Eklenecek kayıtlar · ${studies} araştırma sürümü, ${drafts} taslak, ${cases} vaka.</p>
        ${result.titles.map(t => `<small>${e(t)}</small>`).join("")}
        <small>${result.skipped} aynı kayıt atlanacak.</small>
        ${copy ? hint(result.conflicts + " kayıt aynı kimlikle farklı içerik taşıyor. Yerel kayıtlar korunacak ve farklı içerik ayrı kopya olarak eklenecek.", "warn") : ""}
        ${hint("Geçmiş yalnızca inceleme için açılır. Hiçbir koşu başlatılmaz.")}
        <div class="actions">${btn(count ? "İptal" : "Kapat", "close")}
        ${count ? `<button id="apply-restore" class="primary">${copy ? "Ayrı kopya olarak ekle" : "Geri yükle"}</button>` : ""}</div></div>`)
      if (!count) return
      $("#apply-restore").onclick = async event => {
        event.target.disabled = true
        try {
          await api("restore", {text, token: result.token, confirm: copy ? "copy" : "restore"})
          dlg.close()
          location.hash = "history"
          notify("Yerel kayıtlar geri yüklendi.")
        } catch (err) { dlg.close(); notify(err.message) }
      }
    } catch (err) { notify(err.message) }
  }
}
