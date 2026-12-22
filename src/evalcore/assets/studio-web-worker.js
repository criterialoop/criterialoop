"use strict"
importScripts("pyodide/pyodide.js")

const workspace = "/studio-workspace"
const writeSync = (py, populate) => new Promise((resolve, reject) =>
  py.FS.syncfs(populate, err => err ? reject(err) : resolve()))

const ready = (async () => {
  const py = await loadPyodide({indexURL: "pyodide/"})
  await py.loadPackage(["pydantic", "pyyaml", "ssl", "hashlib", "sqlite3", "pyodide/DOTENV_WHEEL"])
  const packed = await fetch("engine.zip")
  if (!packed.ok) throw Error("Motor indirilemedi.")
  py.unpackArchive(await packed.arrayBuffer(), "zip", {extractDir: "/app"})
  py.FS.mkdir(workspace)
  py.FS.mount(py.FS.filesystems.IDBFS, {}, workspace)
  py.runPython(`import sys
sys.path.insert(0, '/app')
from evalcore.studio_web import browser_workspace, dispatch
studio = browser_workspace('${workspace}')`)
  return py
})()

let failed = false
let scipy
self.onmessage = async ({data: {id, body}}) => {
  try {
    const py = await ready
    // The lock covers all tabs on the origin. Load current durable data before
    // every operation, and acknowledge writes only once IndexedDB commits them.
    if (!navigator.locks) throw Error("Bu tarayıcı güvenli yerel kayıt için Web Locks desteği gerektirir.")
    await navigator.locks.request("criterialoop-studio-workspace", async () => {
      if (failed) throw Error("Kayıt açılamadı. Sayfayı yenile.")
      await writeSync(py, true)
      if (body.op === "budget" && !scipy) scipy = py.loadPackage("scipy")
      if (body.op === "budget") await scipy
      py.globals.set("_studio_payload", JSON.stringify(body))
      const result = JSON.parse(py.runPython("dispatch(studio, _studio_payload)"))
      if (result.changed) {
        try { await writeSync(py, false) }
        catch {
          failed = true
          throw Error("Tarayıcı kaydı tamamlanamadı. Sayfayı yenile ve disk alanını kontrol et.")
        }
      }
      postMessage({id, ...result})
    })
  } catch (err) {
    console.error(err)
    postMessage({id, error: err.message || "Tarayıcı motoru açılamadı. Sayfayı yenile."})
  }
}
