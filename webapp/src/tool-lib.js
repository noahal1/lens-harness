/* custom-tool library persisted in localStorage — shared by StudioApp & SettingsDialog */
export function toolLib() {
  try { return JSON.parse(localStorage.getItem('lens-tools') || '[]') } catch (e) { return [] }
}
export function saveToolLib(lib) { localStorage.setItem('lens-tools', JSON.stringify(lib)) }
