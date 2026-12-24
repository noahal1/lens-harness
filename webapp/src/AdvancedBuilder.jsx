import React, { useEffect, useState } from 'react'
import { Ic } from './icons.jsx'
import MonacoEditor from './MonacoEditor.jsx'
import { ADV_CHEATS } from './studio-protocol.js'

/* Advanced builder panel (node/edge ops) + raw JSON command tab. */
export default function AdvancedBuilder({ t, zh, sendRaw }) {
  const [advOpen, setAdvOpen] = useState(false)
  const [advTab, setAdvTab] = useState('build')
  const [nodeOp, setNodeOp] = useState('add_node')
  const [nodeName, setNodeName] = useState('')
  const [nodeType, setNodeType] = useState('transform')
  const [nodeSet, setNodeSet] = useState('')
  const [edgeOp, setEdgeOp] = useState('set_edge')
  const [edgeFrom, setEdgeFrom] = useState('')
  const [edgeTo, setEdgeTo] = useState('')
  const [cmdText, setCmdText] = useState('')
  const [advNote, setAdvNote] = useState('')

  useEffect(() => { setAdvNote(t('advNote')) }, [t])

  const applyBuilder = () => {
    const lines = []
    if (nodeName.trim()) {
      const name = nodeName.trim()
      if (nodeOp === 'add_node') {
        let set = {}
        try { set = JSON.parse(nodeSet || '{}') } catch (e) {}
        lines.push(JSON.stringify({ cmd: 'add_node', name, node: { type: nodeType, set } }))
      } else if (nodeOp === 'set_node') {
        let set = {}
        try { set = JSON.parse(nodeSet || '{}') } catch (e) {}
        lines.push(JSON.stringify({ cmd: 'set_node', name, set }))
      } else if (nodeOp === 'remove_node') {
        lines.push(JSON.stringify({ cmd: 'remove_node', name }))
      }
    }
    const from = edgeFrom.trim(), to = edgeTo.trim()
    if (edgeOp === 'set_entry' && from) lines.push(JSON.stringify({ cmd: 'set_entry', entry: from }))
    if (edgeOp === 'set_edge' && from && to) lines.push(JSON.stringify({ cmd: 'set_edge', from, to: to === 'END' ? '__end__' : to }))
    if (edgeOp === 'remove_edge' && from && to) lines.push(JSON.stringify({ cmd: 'remove_edge', from, to }))
    if (lines.length) sendRaw(lines)
    else setAdvNote(t('advFill'))
  }

  return (
    <details className="raw" id="advPanel" open={advOpen} onToggle={(e) => setAdvOpen(e.target.open)}>
      <summary>
        <Ic name="sliders" size={12} />
        <span>{t('advTitle')}</span>
        <span className="adv-hint">{t('advHint')}</span>
      </summary>
      <div className="adv-body">
        <div className="adv-tabs">
          <button className={'adv-tab' + (advTab === 'build' ? ' on' : '')} onClick={() => setAdvTab('build')}>{t('advTabBuild')}</button>
          <button className={'adv-tab' + (advTab === 'json' ? ' on' : '')} onClick={() => setAdvTab('json')}>{t('advTabJson')}</button>
        </div>

        {advTab === 'build' && (
          <div className="adv-pane" id="advPaneBuild">
            <div className="adv-row">
              <label>{t('advNodeOp')}</label>
              <select className="rt-input" value={nodeOp} onChange={(e) => setNodeOp(e.target.value)}>
                <option value="add_node">+ 添加节点</option>
                <option value="set_node">改节点</option>
                <option value="remove_node">删节点</option>
              </select>
              <input className="rt-input" placeholder={zh ? '节点名' : 'Node name'} spellCheck={false} value={nodeName} onChange={(e) => setNodeName(e.target.value)} />
            </div>
            {nodeOp !== 'remove_node' && (
              <div className="adv-row">
                <label>{t('advNodeType')}</label>
                <select className="rt-input" value={nodeType} onChange={(e) => setNodeType(e.target.value)}>
                  <option value="transform">transform · 数据变换</option>
                  <option value="llm">llm · 模型调用</option>
                  <option value="tool_loop">tool_loop · 工具调用</option>
                  <option value="interrupt">interrupt · 人工审批</option>
                  <option value="python">python · 内联代码</option>
                  <option value="map">map · 逐项处理</option>
                  <option value="memory">memory · 跨次记忆</option>
                  <option value="subgraph">subgraph · 子编排</option>
                </select>
                <input className="rt-input" placeholder='{"out": "hi {x}"}' spellCheck={false} style={{ flex: 1 }} value={nodeSet} onChange={(e) => setNodeSet(e.target.value)} />
              </div>
            )}
            <div className="adv-row">
              <label>{t('advEdgeOp')}</label>
              <select className="rt-input" value={edgeOp} onChange={(e) => setEdgeOp(e.target.value)}>
                <option value="set_edge">+ 连边</option>
                <option value="remove_edge">删边</option>
                <option value="set_entry">设入口</option>
              </select>
              <input className="rt-input" placeholder="from / 入口节点" spellCheck={false} value={edgeFrom} onChange={(e) => setEdgeFrom(e.target.value)} />
              <span className="adv-arrow">→</span>
              <input className="rt-input" placeholder="to（END=结束，设入口留空）" spellCheck={false} value={edgeTo} onChange={(e) => setEdgeTo(e.target.value)} />
            </div>
            <div className="adv-row adv-actions">
              <button className="act primary" onClick={applyBuilder}>{t('advApply')}</button>
              <span className="adv-note">{advNote}</span>
            </div>
          </div>
        )}

        {advTab === 'json' && (
          <div className="adv-pane" id="advPaneJson">
            <MonacoEditor id="cmd" language="json" value={cmdText} onChange={setCmdText} height={170} />
            <div className="adv-row" style={{ justifyContent: 'space-between' }}>
              <div className="adv-cheats" id="advCheats">
                {ADV_CHEATS.map(([label, json]) => (
                  <button key={label} onClick={() => setCmdText(json)}>{label}</button>
                ))}
              </div>
              <button
                className="act primary"
                id="send"
                onClick={() => {
                  const lines = cmdText.split('\n').map((l) => l.trim()).filter(Boolean)
                  setCmdText('')
                  sendRaw(lines)
                }}
              >
                {t('send')}
              </button>
            </div>
          </div>
        )}
      </div>
    </details>
  )
}
