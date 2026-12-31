import { useEffect, useRef } from 'react'

/* Vendored Monaco (no CDN): the bootstrap lives at /monaco.js, the bundle at
 * /vendor/monaco/min/vs. Falls back to a styled <textarea> when the bundle is
 * missing (offline resilience) — same contract: value + onChange. */
let bootstrapStarted = false
const readyCbs = []
let monacoBroken = false
let monacoReady = false

function startBootstrap() {
  if (bootstrapStarted || typeof window === 'undefined') return
  bootstrapStarted = true
  const s = document.createElement('script')
  s.src = '/monaco.js'
  s.onload = () => {
    /* monaco.js exposes window.lensMonaco; it manages its own AMD loading.
     * We poll for readiness so multiple mounts serialize naturally. */
    const poll = setInterval(() => {
      if (window._lensMonacoBroken) { monacoBroken = true; clearInterval(poll); readyCbs.splice(0).forEach((cb) => cb()) }
      else if (window.monaco) { monacoReady = true; clearInterval(poll); readyCbs.splice(0).forEach((cb) => cb()) }
    }, 120)
    setTimeout(() => { if (!monacoReady && !monacoBroken) { monacoBroken = true; clearInterval(poll); readyCbs.splice(0).forEach((cb) => cb()) } }, 8000)
  }
  s.onerror = () => { monacoBroken = true; readyCbs.splice(0).forEach((cb) => cb()) }
  document.head.appendChild(s)
}

function whenReady(cb) {
  if (monacoReady || monacoBroken) cb()
  else readyCbs.push(cb)
}

export default function MonacoEditor({ id, value, language = 'python', onChange, height = 160 }) {
  const hostRef = useRef(null)
  const edRef = useRef(null)
  const cbRef = useRef(onChange)
  cbRef.current = onChange
  const valRef = useRef(value)

  useEffect(() => {
    startBootstrap()
    let disposed = false
    whenReady(() => {
      if (disposed || !hostRef.current) return
      if (monacoBroken || !window.lensMonaco) {
        const ta = document.createElement('textarea')
        ta.id = id
        ta.spellCheck = false
        ta.value = valRef.current || ''
        ta.style.cssText = 'width:100%;min-height:' + (height - 20) + 'px;font-family:var(--code-font-family,monospace);font-size:12px;line-height:1.58;background:#17181c;color:#f3ead9;border:0;border-radius:5px;padding:8px;box-sizing:border-box'
        ta.addEventListener('input', () => cbRef.current && cbRef.current(ta.value))
        hostRef.current.appendChild(ta)
        edRef.current = { getValue: () => ta.value, setValue: (v) => { ta.value = v } }
        return
      }
      edRef.current = window.lensMonaco({
        container: hostRef.current,
        value: valRef.current || '',
        language,
        onChange: (v) => cbRef.current && cbRef.current(v),
      })
    })
    return () => { disposed = true; if (edRef.current && edRef.current.dispose) edRef.current.dispose(); edRef.current = null }
  }, [])

  useEffect(() => {
    if (edRef.current && value !== undefined && edRef.current.getValue() !== value) edRef.current.setValue(value)
  }, [value])

  return <div ref={hostRef} id={id + '_host'} style={{ height, border: '1px solid var(--st-line-strong, rgba(243, 234, 217,0.17))', borderRadius: 5, overflow: 'hidden', background: '#17181c' }} />
}
