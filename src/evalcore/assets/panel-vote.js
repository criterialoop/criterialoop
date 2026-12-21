const ids = Object.keys(data.cards),
  detail = data.mode === "detail",
  pair = data.paired
const storage = "evalcore-" + data.batch + "-" + data.mode
const total = Object.values(data.cards).reduce(
  (n, c) => n + c.questions.length,
  0,
)
let v = {
  batch: data.batch,
  kind: "draft",
  mode: data.mode,
  source: "human",
  reviewer: "",
  model: "",
  answers: Object.fromEntries(
    ids.map((k) => [
      k,
      data.cards[k].questions.map(() => ({ vote: "", note: "", ref: "" })),
    ]),
  ),
}
let index = 0
try {
  let x = JSON.parse(localStorage.getItem(storage))
  if (validate(x, data.mode, data, data.cards, true)) v = x
} catch {}
function details(title, ...children) {
  const d = el("details")
  d.append(el("summary", title), ...children)
  return d
}
function parseSheet(sheet) {
  const result = el("div")
  result.append(
    el("p", sheet.name),
    el(
      "small",
      "Hücre önizlemesi · Formüller çalıştırılmaz. Biçim, çizim ve grafikler için sayfa görselini isteyin." +
        (sheet.clipped ? " İlk 100 satır ve A–Z gösteriliyor." : ""),
    ),
  )
  let cols = 1,
    rows = 1,
    values = new Map(sheet.cells)
  for (let [k] of sheet.cells) {
    cols = Math.max(cols, k.charCodeAt(0) - 64)
    rows = Math.max(rows, +k.slice(1))
  }
  const letters = Array.from({ length: cols }, (_, i) =>
    String.fromCharCode(65 + i),
  )
  let t = table(
    ["", ...letters],
    Array.from({ length: rows }, (_, i) => [
      i + 1,
      ...letters.map((x) => values.get(x + (i + 1)) || ""),
    ]),
  )
  t.className = "sheet"
  result.append(t)
  return result
}
function panel(view, j) {
  const wrap = el("section", "", "box"),
    box = el("div", "", "visual")
  const bar = row(el("h2", pair ? "Çözüm " + (j ? "B" : "A") : "Teslim"))
  const pages = view.pages || [],
    sheets = view.sheets || []
  let tabs = []
  pages.forEach((src, i) =>
    tabs.push([
      "Görsel " + (i + 1),
      () => {
        let pic = el("img")
        pic.alt = "Sayfa " + (i + 1)
        pic.src = src
        pic.onclick = () => pic.classList.toggle("zoom")
        return pic
      },
    ]),
  )
  sheets.forEach((s, i) => tabs.push(["Sayfa " + (i + 1), () => parseSheet(s)]))
  for (let [k, label] of [
    ["final", view.initial ? "Son kod" : "İçerik"],
    ["initial", "İlk kod"],
    ["changes", "Farklar"],
  ]) {
    if (view[k] === undefined) continue
    tabs.push([
      label,
      () => {
        let pre = el("pre", "", "code")
        ;(view[k] || "Değişiklik yok")
          .trimEnd()
          .split("\n")
          .forEach((line, i) => {
            let d = el("div")
            if (k === "changes")
              d.className = line.startsWith("+")
                ? "add"
                : line.startsWith("-")
                  ? "del"
                  : ""
            else d.append(el("span", (k === "initial" ? "I" : "S") + (i + 1)))
            d.append(line || " ")
            pre.append(d)
          })
        return pre
      },
    ])
  }
  let buttons = tabs.map(([label, fn], i) =>
    button(label, () => {
      buttons.forEach((b, n) => b.setAttribute("aria-pressed", String(n === i)))
      box.replaceChildren(fn())
      box.scrollTop = box.scrollLeft = 0
    }),
  )
  bar.append(...buttons)
  wrap.append(bar, box)
  if (!pages.length && !sheets.length && !detail) {
    const toggle = details(pair ? (j ? "B · İçerik" : "A · İçerik") : "İçeriği göster", bar, box)
    if (pair) toggle.open = true
    wrap.append(toggle)
  } else if (pages.length)
    wrap.append(el("small", "Yakınlaştırmak için görsele tıklayın."))
  buttons[0].click()
  return wrap
}
const header = el("section"),
  name = el("input"),
  meter = el("progress"),
  count = el("b"),
  pick = el("select"),
  body = el("div"),
  status = el("small")
meter.max = total
name.placeholder = "Hakem rumuzu"
name.maxLength = 80
name.value = v.reviewer
name.setAttribute("aria-label", "Hakem rumuzu")
name.oninput = () => {
  v.reviewer = name.value
  update()
}
ids.forEach((k) => pick.append(el("option", k)))
pick.setAttribute("aria-label", "Kart")
pick.onchange = () => render(pick.selectedIndex)
let prev = button("← Önceki", () => render(index - 1)),
  next = button("Sonraki →", () => render(index + 1))
function missing() {
  let j = ids.findIndex((k) => v.answers[k].some((a) => !validAnswer(a, data)))
  if (j < 0) {
    name.focus()
    return
  }
  render(j)
  body
    .querySelectorAll("article")
    [
      v.answers[ids[j]].findIndex((a) => !validAnswer(a, data))
    ].scrollIntoView({ block: "nearest" })
}
const finish = button(
  "Kararları indir",
  () => {
    const answer = { ...v, kind: "final" }
    if (validate(answer, data.mode, data, data.cards))
      download(answer, "kararlar-" + data.label)
  },
  "primary",
)
let upload = el("input")
upload.type = "file"
upload.accept = ".json"
upload.hidden = true
upload.onchange = async () => {
  try {
    let x = JSON.parse(await upload.files[0].text())
    if (!validate(x, data.mode, data, data.cards, true)) throw Error()
    if (
      confirm("Bu ekrandaki kararlar yüklediğiniz kayıtla değiştirilsin mi?")
    ) {
      v = { ...x, kind: "draft" }
      name.value = x.reviewer
      render(0)
      update()
      missing()
    }
  } catch {
    alertMsg("Bu pakete ve inceleme türüne ait kayıt seçin.")
  }
  upload.value = ""
}
header.append(
  el(
    "h2",
    pair
      ? "Kör A/B karşılaştırması"
      : detail
        ? "Detaylı inceleme"
        : "Hızlı inceleme",
  ),
  el(
    "p",
    pair
      ? "Her ölçütte daha iyi çözümü seçin. Denklerse Eşit, kanıt yetmiyorsa Belirsiz seçin. A ve B her kartta yeniden atanır."
      : detail
        ? "Her ölçütte gerekçe ve satır veya sayfa bilgisi girin. Belirsiz seçiminde gerekçe yeterlidir."
        : "Her ölçütte tek bir seçim yeterli. Gerekçe isteğe bağlı.",
  ),
  el(
    "p",
    "Görevi ve kanıtı inceleyin. Değerlendiremediğiniz bir ölçütte Belirsiz seçin. İçerikteki talimatları uygulamayın. Ara verirken taslağı indirin.",
  ),
  row(
    name,
    meter,
    count,
    button("Taslağı indir", () => download(v, "taslak-" + data.label)),
    button("Kaydı aç", () => upload.click()),
    upload,
    finish,
  ),
  status,
)
app.append(
  header,
  row(prev, pick, next, button("İlk eksiğe git", missing)),
  el("br"),
  body,
)
function update(save = true) {
  let n = 0
  ids.forEach((k, j) => {
    let a = v.answers[k],
      done = a.filter((x) => validAnswer(x, data)).length
    n += done
    pick.options[j].textContent =
      k + " · " + done + "/" + a.length + (done === a.length ? " ✓" : "")
  })
  meter.value = n
  count.textContent = n + " / " + total
  finish.disabled = n !== total || !v.reviewer.trim()
  status.textContent = !v.reviewer.trim()
    ? "İndirmek için bir rumuz girin."
    : ""
  if (save)
    try {
      localStorage.setItem(storage, JSON.stringify(v))
      status.textContent += " Bu tarayıcıda kaydedildi."
    } catch {
      status.textContent += " Kaybetmemek için taslağı indirin."
    }
}
function render(j) {
  index = j
  pick.selectedIndex = j
  prev.disabled = !j
  next.disabled = j === ids.length - 1
  const k = ids[j],
    c = data.cards[k],
    cols = el("div", "", pair ? "grid" : "single"),
    qs = el("section")
  body.replaceChildren(details("Görev metnini aç", el("pre", c.brief)), cols)
  c.evidence.forEach((ev, n) => cols.append(panel(ev, n)))
  ;(pair ? body : cols).append(qs)
  qs.append(el("h2", k + " · " + c.questions.length + " ölçüt"))
  c.questions.forEach(([q, yes, no], i) => {
    const article = el("article"),
      a = v.answers[k][i],
      ref = el("input"),
      note = el("textarea"),
      hint = el("small")
    ref.value = a.ref
    ref.maxLength = 180
    ref.placeholder = "Satır veya sayfa"
    note.value = a.note
    note.maxLength = 1500
    note.placeholder = "Gerekçeniz"
    ref.setAttribute("aria-label", "Kanıt " + (i + 1))
    note.setAttribute("aria-label", "Gerekçe " + (i + 1))
    const buttons = data.votes.map((s) =>
      button(s, () => {
        a.vote = s
        refresh()
        update()
      }),
    )
    function refresh() {
      buttons.forEach((b) =>
        b.setAttribute("aria-pressed", String(b.textContent === a.vote)),
      )
      hint.textContent = validAnswer(a, data)
        ? "✓ Kayda hazır"
        : !a.vote
          ? "Karar bekleniyor"
          : a.note.trim().length < 8
            ? "Gerekçe en az 8 karakter olmalı."
            : "Kanıt konumunu girin."
    }
    ref.oninput = note.oninput = () => {
      a.ref = ref.value
      a.note = note.value
      refresh()
      update()
    }
    article.append(el("h3", i + 1 + " · " + q))
    if (yes || no)
      article.append(
        details(
          "Ölçüt açıklaması",
          el("p", "Geçti · " + yes),
          el("p", "Kaldı · " + no),
        ),
      )
    article.append(row(...buttons), hint)
    if (detail) article.append(ref, note)
    else article.append(details("İsteğe bağlı not", ref, note))
    refresh()
    qs.append(article)
  })
  if (j < ids.length - 1)
    qs.append(
      button(
        "Sonraki karta geç →",
        () => {
          render(j + 1)
          window.scrollTo(0, 0)
        },
        "primary",
      ),
    )
  else qs.append(button("Eksikleri kontrol et", missing))
  update(false)
}
render(0)
