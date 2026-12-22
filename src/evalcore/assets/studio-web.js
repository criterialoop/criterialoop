"use strict"
// The regular Studio script uses this transport only on the published site.
const browserWorker = new Worker("studio-web-worker.js")
const browserRequests = new Map()
let browserRequestId = 0
let browserError
const failBrowser = () => {
  browserError = Error("Tarayıcı motoru açılamadı. Sayfayı yenile.")
  for (const {reject} of browserRequests.values()) reject(browserError)
  browserRequests.clear()
}
browserWorker.onmessage = ({data}) => {
  const request = browserRequests.get(data.id)
  if (!request) return
  browserRequests.delete(data.id)
  if (data.error) request.reject(Error(data.error))
  else request.resolve(data.value)
}
browserWorker.onerror = failBrowser
window.studioBrowserApi = (body) => new Promise((resolve, reject) => {
  if (browserError) return reject(browserError)
  const id = ++browserRequestId
  browserRequests.set(id, {resolve, reject})
  browserWorker.postMessage({id, body})
})

window.studioLegacyControls = () => {
  try {
    if (!localStorage.getItem("criterialoop.studio.web.v1")) return ""
    return `<section class="card stack section"><h2>Önceki tarayıcı taslakları</h2>
      <p>Önceki web sürümünden kalan taslaklarını güncel Studio’ya aktarabilirsin.</p>
      <div class="actions"><button type="button" id="legacy-import" class="primary">Taslakları aktar</button>
      <button type="button" id="legacy-export">Özgün kayıtları indir</button></div></section>`
  } catch { return "" }
}
window.bindStudioLegacy = () => {
  const previous = localStorage.getItem("criterialoop.studio.web.v1")
  if (!previous || !document.querySelector("#legacy-import")) return
  document.querySelector("#legacy-export").onclick = () => save("criterialoop-previous-drafts.json", previous)
  document.querySelector("#legacy-import").onclick = async (event) => {
    event.target.disabled = true
    try {
      const {entries} = JSON.parse(previous)
      const result = await api("legacy-import", {entries})
      notify(n(result.imported) + " önceki taslak aktarıldı. Geçmiş bölümünden açabilirsin.")
      location.hash = "history"
    } catch (err) { notify(err.message) }
    finally { event.target.disabled = false }
  }
}
