/* Wire protocol + shared view constants for the Studio surface.
   Pure, React-free helpers: POST /api/studio, tool-intent parsing, command labels. */

export const TPL_ICON = {
  sequential: 'link',
  memory_vars: 'bookmark',
  graph_state: 'split',
  llm_tool_loop: 'bot',
  kb_rag: 'database',
  approval: 'shield',
  supervisor: 'compass',
  orchestrator_workers: 'layers',
  reflection: 'mirror',
  plan_execute: 'map',
  master_router: 'share-2',
  map_reduce: 'zap',
  retry_loop: 'refresh-cw',
  fallback: 'shield',
  debate: 'scale',
  oee_investigation: 'activity',
  stock_invest_desk: 'scale',
  stock_screener: 'compass',
}

export const FEATURED_TPLS = ['sequential', 'llm_tool_loop', 'approval', 'supervisor', 'oee_investigation']

export function diffBadge(difficulty, zh) {
  const d = String(difficulty || 'beginner').toLowerCase()
  if (d === 'advanced') return { cls: 'adv', label: zh ? '实战' : 'Advanced' }
  if (d === 'intermediate') return { cls: 'mid', label: zh ? '进阶' : 'Intermediate' }
  return { cls: 'beg', label: zh ? '入门' : 'Beginner' }
}

export function llmBadge(usesRealLlm, zh) {
  const m = String(usesRealLlm || 'no').toLowerCase()
  if (m === 'yes') return { cls: 'yes', label: zh ? '模型节点（可接真模型）' : 'Model node (LLM-ready)' }
  if (m === 'optional') return { cls: 'opt', label: zh ? '可接真模型' : 'Mock / LLM' }
  return { cls: 'no', label: zh ? '不调用模型' : 'No model calls' }
}

export const ADV_CHEATS = [
  ['add_node', '{"cmd":"add_node","name":"n1","node":{"type":"transform","set":{"out":"hi {x}"}}}'],
  ['set_edge', '{"cmd":"set_edge","from":"a","to":"n1"}'],
  ['set_entry', '{"cmd":"set_entry","entry":"n1"}'],
  ['remove_node', '{"cmd":"remove_node","name":"n1"}'],
]

export async function api(payload) {
  const r = await fetch('/api/studio', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  })
  return r.json()
}

export function parseToolIntent(raw) {
  const zhAdd = raw.match(/^加(?:一?个)?工具\s*([\w\u4e00-\u9fff-]+)\s*(?:用来|做|，|,|:|：)\s*(.+)$/)
  const enAdd = raw.match(/^add (?:a )?tool\s+([\w-]+)\s*(?:that|to|:)?\s*(.+)$/i)
  const zhDel = raw.match(/^(?:删除|移除)工具\s*([\w\u4e00-\u9fff-]+)$/)
  if (zhAdd || enAdd) {
    const m = zhAdd || enAdd
    return { cmd: 'add_tool', name: m[1], desc: m[2].trim() }
  }
  if (zhDel) return { cmd: 'remove_tool', name: zhDel[1] }
  return null
}

/* Human-readable label for a wire command shown in the chat transcript. */
export function friendlyCmd(p, zh) {
  if (!p || typeof p !== 'object' || !p.cmd) return null
  switch (p.cmd) {
    case 'init': return (zh ? '新建编排：' : 'New orchestration: ') + (p.template || '')
    case 'run': return zh ? '运行编排' : 'Run orchestration'
    case 'get_spec': return 'get_spec'
    case 'set_llm': return p.clear ? 'mock' : (p.provider || '') + ':' + (p.model || '')
    case 'merge_template': return (zh ? '合并编排 ' : 'merge ') + (p.template || '') + (p.prefix ? ' (' + p.prefix + '_)' : '')
    default: return null
  }
}
