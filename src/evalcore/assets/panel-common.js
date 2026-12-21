"use strict"
const data = JSON.parse(document.querySelector("#data").textContent)
const app = document.querySelector("#app")
function el(type, txt = "", cls = "") {
  const n = document.createElement(type)
  n.textContent = txt
  n.className = cls
  return n
}
function button(text, fn, cls = "") {
  let b = el("button", text, cls)
  b.onclick = fn
  return b
}
function row(...items) {
  const n = el("div", "", "row")
  n.append(...items)
  return n
}
function alertMsg(text) {
  const n = document.querySelector("#message")
  n.textContent = text
  if (text) n.scrollIntoView({ block: "nearest" })
}
function download(x, name) {
  const a = document.createElement("a")
  a.href = URL.createObjectURL(
    new Blob([JSON.stringify(x, null, 2)], { type: "application/json" }),
  )
  a.download = name + ".json"
  a.click()
  setTimeout(() => URL.revokeObjectURL(a.href), 3000)
}
function table(head, rows) {
  let t = el("table")
  for (let [i, values] of [head, ...rows].entries()) {
    let tr = t.insertRow()
    for (let v of values) tr.append(el(i ? "td" : "th", v))
  }
  return t
}
function exact(obj, keys) {
  return (
    obj &&
    typeof obj === "object" &&
    Object.keys(obj).length === keys.length &&
    keys.every((k) => Object.hasOwn(obj, k))
  )
}
function validAnswer(a, s) {
  if (
    !a ||
    !s.votes.includes(a.vote) ||
    typeof a.note !== "string" ||
    typeof a.ref !== "string" ||
    a.note.length > 1500 ||
    a.ref.length > 180
  )
    return false
  if ((s.source === "ai" || s.label === "detayli") && a.note.trim().length < 8)
    return false
  return (
    s.label !== "detayli" || a.vote === "Belirsiz" || a.ref.trim().length > 0
  )
}
function validate(v, mode, s, keys, draft = false) {
  if (
    !s ||
    !v ||
    v.batch !== data.batch ||
    v.source !== s.source ||
    v.mode !== mode ||
    (!draft && v.kind !== "final") ||
    typeof v.reviewer !== "string" ||
    v.reviewer.length > 80 ||
    (!draft && !v.reviewer.trim()) ||
    typeof v.model !== "string" ||
    v.model.length > 100 ||
    (s.source === "ai" ? !v.model.trim() : v.model !== "") ||
    !exact(v.answers, Object.keys(keys))
  )
    return false
  return Object.entries(keys).every(([k, c]) => {
    const a = v.answers[k]
    return (
      Array.isArray(a) &&
      a.length === c.questions.length &&
      a.every(
        (x) =>
          exact(x, ["vote", "note", "ref"]) &&
          (draft
            ? typeof x.note === "string" &&
              typeof x.ref === "string" &&
              (x.vote === "" || s.votes.includes(x.vote))
            : validAnswer(x, s)),
      )
    )
  })
}
