"use strict"

// This panel is deliberately separate from the runnable study and the allocation calculator.
async function transferView(host, id, selection, saved) {
  const plan = project.plan
  const request = (mode, body = {}) => api("allocation", { id, mode, ...body })
  const first = selection ? await request("start", { selection }) : await request("resume")
  if (!host.isConnected || host.querySelector(".transfer")) return
  const layout = host.querySelector(".budget-layout")
  layout.hidden = true
  const root = document.createElement("section")
  root.className = "transfer stack"
  host.append(root)
  const draft = first.draft
  const c = first.choice
  const all = c.models === plan.profiles.length
  const threshold = (label, key, min = 0, max = "") =>
    input(
      label,
      key,
      draft[key],
      "",
      "number",
      `step="any" min="${min}" ${max ? 'max="' + max + '"' : ""}`,
    )
  const reasons = {
    questions:
      "Bu soruların bağımsız olduğunu ve tekrar sayısının araştırmaya uygunluğunu nasıl değerlendirdin?",
    profiles: "Bu profiller hangi kullanıcıları veya kullanım koşullarını temsil ediyor?",
    effect: "Hangi büyüklükte bir fark kararını değiştirir ve neden?",
    quality: "Başarı kaybı ve gerileme artışı için seçtiğin iki sınırın dayanağı nedir?",
  }
  const why = (key) =>
    `<label>${reasons[key]}<textarea rows="2" maxlength="2000" name="why_${key}">${e(draft.reasons[key])}</textarea></label>`
  const option = (key, v) => {
    const src = library.catalog[first.package]?.[key] || library.catalog["cases-en"]?.[key]
    return `<div><label class="pick"><input type="checkbox" name="extra" value="${e(key)}" ${draft.extra.includes(key) ? "checked" : ""} ${v.conflict ? "disabled" : ""}><span>${e(v.title)}<small>${e(key)} · ${e(v.family)}${v.conflict ? " · " + e(v.conflict) : ""}</small></span></label>
    ${src ? `<details><summary>Soruyu incele</summary><p class="reading">${e(src.prompt)}</p>${src.change && plan.arms.some((a) => a.method === "sdd") ? hint(src.change) : ""}</details>` : ""}
    ${v.custom ? `<label data-family ${draft.extra.includes(key) ? "" : "hidden"}>Kaynak vaka ailesi<input type="text" maxlength="2000" data-task="${e(key)}" placeholder="${e(key)}" value="${e(draft.families[key] || "")}"></label>` : ""}</div>`
  }

  root.innerHTML = `<div class="row"><div><div class="over">${first.recommended ? "Bütçe önerisi" : "Seçilen alternatif"} · ${first.calibrated ? "Pilot verisi" : "Ön plan"}</div><h2>Yeni sürümün tasarımı</h2></div><button type="button" data-back>← Hesaba dön</button></div>
  <div class="grid">
   <div class="stack" data-edit>
    <section class="card fields">
     <div class="row"><h3>1 · Kapsam ve tekrarlar</h3>${pill("Kaynak · v" + plan.revision)}</div>
     <p class="compact">${e(plan.hypothesis)}</p>
     <div class="budget-nums">${[
       [c.questions, "Bağımsız soru"],
       [c.models, "Profil"],
       [c.repeats, "Ana tekrar"],
     ]
       .map(([v, t]) => `<div><b>${n(v)}</b><small>${t}</small></div>`)
       .join("")}</div>
     <small>${plan.arms.map((a) => e(a.id + " · " + a.description)).join(" / ")} · Pilot kapsamı içinde ${first.pilot_repeats} tekrar.</small>
     <details><summary>Önceki planla karşılaştır</summary>
     ${budgetTable(
       ["Ölçü", "v" + plan.revision, "Yeni hedef"],
       [
         [false, "Soru", plan.task_ids.length, c.questions],
         [false, "Profil", plan.profiles.length, c.models],
         [false, "Pilot tekrarı", plan.pilot_repeats, first.pilot_repeats],
         [false, "Ana tekrar", plan.main_repeats, c.repeats],
         [false, "Koşu sınırı", n(plan.max_runs), n(first.max_runs)],
         [false, "Jev sınırı", n(plan.max_judge_calls), n(first.max_judge_calls)],
       ],
     )}
     <p>${e(plan.primary)}</p><small>Hipotez, yöntemler, mevcut sorular, hakem, tohum, süre sınırları ve diğer protokol ayarları korunur.</small></details>
     ${number("Yeni sürüm numarası", "revision", draft.revision)}
     ${why("questions")}
    </section>
    <section class="card fields"><h3>2 · Profil seçimi</h3>
     <small>${all ? "Tüm profiller korunuyor." : "Tam " + c.models + " profil seç. Sonuçlara bakarak model seçilmez."}</small>
     ${plan.profiles.map((m, i) => `<label class="pick"><input type="checkbox" name="profiles" value="${i}" ${draft.profiles.includes(i) ? "checked" : ""} ${all ? "disabled" : ""}><span>${e(m.id)}<small>${e(m.provider)} · ${e(m.effort)}</small></span></label>`).join("")}
     ${why("profiles")}
    </section>
    <section class="card fields"><div class="row"><h3>3 · Bağımsız sorular</h3>${pill(n(c.questions) + " hedef")}</div>
     <details><summary>${plan.task_ids.length} kaynak soru korunuyor</summary><p>${plan.task_ids.map(e).join(" · ")}</p></details>
     <small>Ek soruları kendin seç. Aynı aileye veya bilinen aynı kaynağa dayanan iki soru bağımsız sayılmaz. Kayıtsız sorulara yer tutucu eklenmez.</small>
     <div class="case-list">${
       Object.entries(first.choices)
         .map(([k, v]) => option(k, v))
         .join("") || hint("Eklenebilir soru yok. Tasarımı kaydedip uyumlu vakaları hazırla.")
     }</div>
     <small>Yerleşik sorulara İngilizce, doğrulanmış banka vakaları eklenebilir. Özel paketlerde aynı paketin soruları kullanılır.</small>
     <div>${link("cases", "Vaka bankasına git →")}</div><small>Ayrılmadan önce tasarımı kaydet. Yeni vakaları doğruladıktan sonra aynı çalışmanın Koşu bütçesi sekmesinden tasarımı aç.</small></section>
    <section class="card fields"><h3>4 · Karar ölçütleri</h3>
     ${
       plan.arms.some((a) => a.method === "sdd")
         ? `
     ${threshold("Anlamlı süre kazancı (sn)", "minimum_seconds", 0.001)}
     ${why("effect")}
     <div class="two">${threshold("En çok tam başarı kaybı (puan)", "max_success_loss_pp", 0, 99.99999)}${threshold("En çok gerileme artışı (puan)", "max_regression_increase_pp", 0, 99.99999)}</div>
     ${why("quality")}
     <small>${plan.design.runtime_bound ? "Belgeli toplam süre sınırı · " + n(plan.design.runtime_bound.seconds) + " sn" : "Belgeli toplam süre sınırı yok. V3 seyrek gecikme kontrolünü uygular."}</small>`
         : threshold("Anlamlı başarı farkı (yüzde puan)", "minimum_gain_pp", 0.001, 99.99999) +
           why("effect")
     }
     <small>Gerekçeler yeni sürümün protokolüne yazılır. Önceki sürümün onayları ve sonuçları taşınmaz.</small>
    </section>
   </div>
   <aside class="stack sticky">
    <section class="card fields">
     <div class="row"><h3>Planın yükü</h3>${pill("Yedek %" + draft.selection.limits.reserve)}</div>
     <div><div class="row"><strong>Koşu</strong><b>${n(c.runs)} / ${n(first.max_runs)}</b></div><meter max="${first.max_runs}" value="${c.runs}"></meter>
     <small>${n(c.pilot)} pilot ve ${n(c.main)} ana koşu · ${n(c.agent_steps)} ajan adımı</small></div>
     <div><div class="row"><strong>Jev isteği</strong><b>${n(c.judge_calls)} / ${n(first.max_judge_calls)}</b></div><meter max="${first.max_judge_calls}" value="${c.judge_calls}"></meter>
     <small>Yeni sınırlar, varsa koşu ve Jev yedeği düşüldükten sonra kalan tutarlardır.</small></div>
     <div data-money></div>
    </section>
    <section class="card fields"><div data-check aria-live="polite"></div>
     <div class="actions"><button type="button" data-save-design>Tasarımı kaydet</button><button type="button" data-create-design class="primary">Yeni sürümü oluştur →</button></div>
     <small>Kaydetmek bu kaynak için tek taslağı günceller. Oluşturmak ayrı bir çalışma açar. İkisi de ücretli çağrı başlatmaz.</small>
     <div data-feedback role="status"></div>
    </section>
   </aside>
  </div>`
  const get = (s) => root.querySelector(s)
  const edit = get("[data-edit]"),
    saveBtn = get("[data-save-design]"),
    createBtn = get("[data-create-design]"),
    feedback = get("[data-feedback]"),
    back = get("[data-back]")
  let latest = first,
    version = first.version,
    seq = 0,
    timer,
    dirty = false
  const read = () => {
    const result = structuredClone(draft)
    for (const f of edit.querySelectorAll('input[type="number"]')) {
      if (!f.checkValidity() || (f.name === "revision" && !f.value))
        throw Error("Geçersiz değer · " + f.closest("label").firstChild.textContent)
      result[f.name] = f.value === "" ? (f.name === "minimum_gain_pp" ? 0 : null) : f.valueAsNumber
    }
    for (const f of edit.querySelectorAll("textarea")) result.reasons[f.name.slice(4)] = f.value
    result.profiles = [...edit.querySelectorAll("[name=profiles]:checked")].map((f) =>
      Number(f.value),
    )
    result.extra = [...edit.querySelectorAll("[name=extra]:checked")].map((f) => f.value)
    result.families = Object.fromEntries(
      [...edit.querySelectorAll("[data-task]")]
        .filter((f) => result.extra.includes(f.dataset.task) && f.value.trim())
        .map((f) => [f.dataset.task, f.value.trim()]),
    )
    return result
  }
  function draw(r) {
    latest = r
    for (const box of edit.querySelectorAll("[name=extra]")) {
      const conflict = r.choices[box.value]?.conflict
      box.disabled = !box.checked && !!conflict
      const entry = r.choices[box.value]
      if (entry)
        box.closest("label").querySelector("small").textContent =
          box.value + " · " + entry.family + (conflict ? " · " + conflict : "")
    }
    const a = r.estimate
    get("[data-money]").innerHTML = !a
      ? hint("Maliyet tahmini için profilleri seç.")
      : `<div class="row"><strong>${a?.total.complete ? "Model ve Jev" : "Bilinen kısım"}</strong><b>${usd(a?.total.mean)}</b></div>
      ${a?.with_reserve != null ? `<small>USD yedeği dahil ${usd(a.with_reserve)}</small>` : ""}
      <small>${r.cap == null ? "Etkin USD sınırı yok." : "Aktarılacak USD sınırı " + usd(r.cap) + "."} ${r.prices_saved ? "Kayıtlı fiyatlar ve seçili profillerin ayarları aktarılır." : "Kaynak sürümün fiyatlarıyla önizleme."} Geçmiş harcama taşınmaz.</small>`
    get("[data-check]").innerHTML =
      `<div class="row"><h3>V3 kontrolü</h3>${pill(n(r.independent) + " / " + n(c.questions) + " vaka")}</div>
    <small>${r.minimum} bağımsız soru alt sınırdır. Hedef gücü veya kesin kararı garanti etmez.</small>
    ${r.gain != null ? hint("Seçilen başarı eşiği için en elverişli durumda bile gözlenen fark yaklaşık " + budgetFmt(r.gain) + " yüzde puana ulaşmalı.") : ""}
    ${r.errors.length ? `<ul>${r.errors.map((x) => `<li>${e(x)}</li>`).join("")}</ul>` : hint("Plan oluşturulabilir. Yeni sürümde smoke ve kalibrasyon gerekir.")}
    ${r.warnings.map((x) => hint(x, "warn")).join("")}`
    saveBtn.disabled = false
    createBtn.disabled = !!r.errors.length
  }
  function failed(err) {
    get("[data-check]").innerHTML = hint(err.message, "danger")
    get("[data-money]").innerHTML = ""
  }
  edit.oninput = (event) => {
    if (event.target.name === "extra") {
      const field = event.target.closest(".pick").parentElement.querySelector("[data-family]")
      if (field) field.hidden = !event.target.checked
    }
    dirty = true
    const generation = ++seq
    clearTimeout(timer)
    saveBtn.disabled = createBtn.disabled = true
    feedback.innerHTML = ""
    timer = setTimeout(async () => {
      try {
        const res = await request("preview", { draft: read() })
        if (generation === seq && root.isConnected) draw(res)
      } catch (err) {
        if (generation === seq) failed(err)
      }
    }, 260)
  }
  async function write(mode) {
    const creating = mode === "create"
    if (
      creating &&
      !confirm(
        `${plan.name} v${latest.draft.revision} ayrı bir çalışma olarak oluşturulsun mu? ${latest.cap == null ? "USD sınırı etkin değil." : "USD sınırı " + usd(latest.cap) + " olarak aktarılacak."} Smoke ve canlı işlemler başlamaz.`,
      )
    )
      return
    if (
      !creating &&
      selection &&
      version &&
      !confirm("Bu kaynağın kayıtlı taslağı yeni seçimle güncellensin mi?")
    )
      return
    saveBtn.disabled = createBtn.disabled = back.disabled = true
    edit.inert = true
    try {
      const r = await request(mode, {
        draft: read(),
        version,
        token: latest.token,
        confirm: creating ? "OLUŞTUR" : undefined,
      })
      if (!root.isConnected) return
      if (creating) {
        location.hash = "study/" + r.id
        notify("Yeni sürüm oluşturuldu. Henüz koşu başlatılmadı.")
        return
      }
      selection = null
      saved()
      version = r.version
      dirty = false
      draw(r)
      feedback.innerHTML = hint("Tasarım kaydedildi. Koşu bütçesinden tekrar açabilirsin.")
    } catch (err) {
      feedback.innerHTML = hint(err.message, "danger")
      draw(latest)
    } finally {
      back.disabled = false
      edit.inert = false
    }
  }
  saveBtn.onclick = () => write("save")
  createBtn.onclick = () => write("create")
  back.onclick = () => {
    if (dirty && !confirm("Kaydedilmemiş tasarım değişiklikleri bırakılsın mı?")) return
    ++seq
    clearTimeout(timer)
    root.remove()
    layout.hidden = false
    host.scrollIntoView({ block: "start" })
  }
  draw(first)
  root.scrollIntoView({ block: "start" })
}
