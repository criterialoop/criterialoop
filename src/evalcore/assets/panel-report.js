const reviews = [],
  box = el("div"),
  upload = el("input"),
  exporter = button(
    "Eşleştirilmiş sonuçları indir",
    () =>
      download(
        { batch: data.batch, keys: data.keys, reviews },
        "ozel-inceleme",
      ),
    "primary",
  )
upload.type = "file"
upload.multiple = true
upload.accept = ".json"
const label = (v) =>
  [data.spec[v.mode].label, v.reviewer, v.model].filter(Boolean).join(" · ")
const head = el("section")
head.append(
  el("h2", "Özel eşleştirme · Yalnızca araştırmacı"),
  el(
    "p",
    "Bu dosyayı ve paketin tamamını hakemle paylaşmayın. Aynı pakete ait nihai JSON kararlarını birlikte açabilirsiniz. Kaynak ve model bilgileri beyana dayanır. Çalışmanın puanları değişmez.",
  ),
  el(
    "p",
    "Tekli kararlar mutlak ölçütleri, ikili oylar göreli tercihi gösterir. Eşit ve Belirsiz ayrı sayılır. Her hakem ayrı raporlanır. Parçalı yapay zekâ yanıtlarının tamamını aynı anda seçin. Sonuçları saklamak için JSON dosyalarını koruyun.",
  ),
  row(upload, exporter),
)
app.append(head, box)
exporter.disabled = true
function subset(s) {
  return Object.fromEntries(
    Object.entries(data.keys).filter(
      ([_, c]) => s.paired === (c.entries.length === 2),
    ),
  )
}
function same(a, b) {
  return (
    a.mode === b.mode &&
    a.reviewer.trim() === b.reviewer.trim() &&
    a.model.trim() === b.model.trim()
  )
}
upload.onchange = async () => {
  let pending = []
  try {
    for (let f of upload.files) {
      if (f.size > 30000000) throw Error()
      let v = JSON.parse(await f.text())
      if (!Object.hasOwn(data.spec, v.mode)) throw Error()
      let s = data.spec[v.mode]
      if (s.source === "ai") {
        const validKeys = subset(s)
        const part = Object.keys(v.answers).filter((k) =>
          Object.hasOwn(validKeys, k),
        )
        if (
          !part.length ||
          !validate(
            v,
            v.mode,
            s,
            Object.fromEntries(part.map((k) => [k, validKeys[k]])),
          )
        )
          throw Error()
        const previous = pending.find((x) => same(x, v))
        if (previous) {
          if (part.some((k) => Object.hasOwn(previous.answers, k)))
            throw Error()
          Object.assign(previous.answers, v.answers)
          continue
        }
      }
      if ([...reviews, ...pending].some((x) => same(x, v))) throw Error()
      pending.push(v)
    }
    for (const v of pending) {
      const s = data.spec[v.mode]
      if (!validate(v, v.mode, s, subset(s))) throw Error()
    }
    reviews.push(...pending)
    alertMsg("")
    render()
  } catch {
    alertMsg(
      "Yükleme reddedildi. Paket, hakem türü, model, eksik karar veya yinelenen hakem kaydını kontrol edin.",
    )
  }
  upload.value = ""
}
function stats(v) {
  const s = data.spec[v.mode],
    groups = new Map(),
    all = []
  for (let [k, answers] of Object.entries(v.answers)) {
    let { entries, questions } = data.keys[k]
    let m = entries[0],
      arms = entries.map((x) => x.arm).sort()
    for (let [i, a] of answers.entries()) {
      let category = [m.task, m.model, arms.join(" / "), questions[i][0]],
        id = JSON.stringify(category)
      let tally = groups.get(id) || { category, n: [0, 0, 0, 0] }
      let n = s.votes.indexOf(a.vote)
      if (s.paired && n < 2) n = arms.indexOf(entries[n].arm)
      tally.n[n]++
      groups.set(id, tally)
      all.push([
        k,
        entries
          .map(
            (e, j) =>
              (s.paired ? (j ? "B → " : "A → ") : "") + e.run + " · " + e.arm,
          )
          .join(" / "),
        i + 1,
        a.vote,
        a.ref,
        a.note,
      ])
    }
  }
  const section = el("section"),
    d = el("details")
  d.append(
    el("summary", "Kararları ve gerekçeleri aç"),
    table(["Kart", "Teslim ve yöntem", "Ölçüt", "Oy", "Kanıt", "Gerekçe"], all),
  )
  section.append(
    row(
      el("h2", label(v)),
      button("Listeden çıkar", () => {
        reviews.splice(reviews.indexOf(v), 1)
        render()
      }),
    ),
    table(
      [
        "Görev",
        "Profil",
        "Yöntem",
        "Ölçüt",
        ...(s.paired
          ? ["İlk yöntem", "İkinci yöntem", "Eşit", "Belirsiz"]
          : s.votes),
      ],
      Array.from(groups.values())
        .sort((a, b) =>
          a.category
            .slice(0, 3)
            .join()
            .localeCompare(b.category.slice(0, 3).join()),
        )
        .map((g) => [...g.category, ...g.n.slice(0, s.votes.length)]),
    ),
    d,
  )
  return section
}
function render() {
  exporter.disabled = !reviews.length
  box.replaceChildren()
  let agreement = []
  for (let [i, v] of reviews.entries()) {
    let peers = reviews
      .slice(0, i)
      .filter((w) => data.spec[w.mode].paired === data.spec[v.mode].paired)
      .map((w) => [
        label(w),
        Object.fromEntries(
          Object.entries(w.answers).map(([k, a]) => [k, a.map((x) => x.vote)]),
        ),
      ])
    if (
      !data.spec[v.mode].paired &&
      Object.values(data.keys).some((k) => k.entries[0].jev)
    )
      peers.push([
        "Jev · kayıtlı görüş",
        Object.fromEntries(
          Object.entries(data.keys).map(([k, c]) => [k, c.entries[0].jev]),
        ),
      ])
    for (let [name, other] of peers) {
      let yes = 0,
        n = 0,
        skip = 0
      for (let [k, answers] of Object.entries(v.answers))
        answers.forEach((x, j) => {
          const b = other[k]?.[j]
          if (!b || [b, x.vote].includes("Belirsiz")) skip++
          else {
            n++
            if (x.vote === b) yes++
          }
        })
      agreement.push([
        name,
        label(v),
        yes + " / " + n,
        n ? ((100 * yes) / n).toFixed(1) + "%" : "—",
        skip,
      ])
    }
  }
  if (agreement.length) {
    let summary = el("section")
    summary.append(
      el("h2", "Karar uyumu"),
      el(
        "p",
        "Yalnız aynı kart ve ölçütteki kesin oyların ham uyumu. Doğruluğu kanıtlamaz.",
      ),
      table(
        [
          "Hakem",
          "Hakem",
          "Aynı / karşılaştırılan",
          "Uyum",
          "Belirsiz veya eksik",
        ],
        agreement,
      ),
    )
    box.append(summary)
  }
  for (let v of reviews) box.append(stats(v))
}
