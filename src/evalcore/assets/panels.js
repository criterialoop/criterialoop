function panelOptions(plan) {
  return `<section class="card fields"><h2>Ek hakem incelemesi</h2>
 <p>Başarı koşulu ve puanlar korunur. Bu incelemeler bağımsızdır. Hiçbirini seçmezsen ek hakem kapalı kalır.</p>
 <small>Plandaki zorunlu insan incelemesi · ${plan.qualitative ? "Açık" : "Kapalı"} · Jev · ${plan.judge ? "Açık" : "Kapalı"}. Bunları yalnızca planın Modeller ve hakem adımında değiştir.</small>
 <label>Aşama<select id="panel-phase"><option value="main">Ana çalışma</option><option value="pilot">Pilot</option></select></label>
 <div id="panel-modes" class="fields">${[
   ["quick", "İnsan · Hızlı", "Tek seçim, isteğe bağlı not"],
   ["detail", "İnsan · Detaylı", "Gerekçe ve kanıt konumu"],
   ["pair", "İnsan · Kör A/B", "Aynı görev, profil ve tekrarda yöntem tercihi"],
   ["ai", "Harici yapay zekâ", "Kör kanıtlar, talimat ve JSON şablonu"],
   [
     "ai-pair",
     "Harici yapay zekâ · Kör A/B",
     "İnsanla aynı karşılaştırma ve kart sırası",
   ],
 ]
   .map(
     ([key, label, desc]) =>
       `<label><input type="checkbox" value="${key}"> ${label} <small>${desc}</small></label>`,
   )
   .join("")}</div>
 <button class="primary" id="panel-create">Özel paketi indir</button><strong role="status" id="panel-note"></strong></section>
 <section class="card"><h2>Kararları birleştirme</h2>
 <ol><li>Notlandırması tamamlanmış aşama için tüm hakemleri tek pakette seç. Her indirme yeni bir kör sıra oluşturur.</li>
 <li>ZIP dosyasını aç. İçeriği kişisel veriler ve kimlik izleri için kontrol et. Her hakeme yalnızca kendi HTML veya JSON dosyasını ver. Görseller için sayfa önizlemeleri, Excel için ayrıca hücre görünümü desteklenir.</li>
 <li>Aynı paketteki <b>ozel-sonuclar.html</b> dosyasını açıp dönen karar JSON dosyalarını birlikte seç. Bu ekran eşleştirme anahtarını içerir.</li></ol>
 <p>Özel paketi paylaşma. Dosyalar açık metindir. Harici servise otomatik yükleme veya ücretli çağrı yapılmaz.</p></section>`
}
function bindPanel(key) {
  const create = $("#panel-create"),
    note = $("#panel-note")
  create.onclick = async () => {
    const modes = Array.from(
      document.querySelectorAll("#panel-modes input:checked"),
      (x) => x.value,
    )
    if (!modes.length) {
      note.textContent = "En az bir inceleme seç."
      return
    }
    create.disabled = true
    note.textContent = "Teslimler doğrulanıyor…"
    try {
      const r = await api("review-pack", {
        id: key,
        phase: $("#panel-phase").value,
        modes,
      })
      const a = document.createElement("a")
      a.href = URL.createObjectURL(
        new Blob([Uint8Array.from(atob(r.zip), (c) => c.charCodeAt(0))], {
          type: "application/zip",
        }),
      )
      a.download = "ozel-hakem-" + r.phase + ".zip"
      a.click()
      setTimeout(() => URL.revokeObjectURL(a.href), 3000)
      note.textContent = r.count + " teslim · Paketi araştırmacıda sakla."
    } catch (err) {
      note.textContent = err.message
    } finally {
      create.disabled = false
    }
  }
}
