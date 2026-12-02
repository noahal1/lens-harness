import React from 'react'
import ReactDOM from 'react-dom/client'
import { Theme } from '@radix-ui/themes'
import '@radix-ui/themes/styles.css'
import './docs.css'
import DocsApp from './DocsApp.jsx'

// Radix Themes migration pilot: the docs page. Design language stays the
// existing light workbench (slate grays, teal accent) — Radix Themes now
// provides the component chrome (buttons, badges, tables) and the palette
// comes from real Radix scale vars instead of hand-picked hexes.
ReactDOM.createRoot(document.getElementById('root')).render(
  <Theme accentColor="teal" grayColor="slate" radius="medium" appearance="light">
    <DocsApp />
  </Theme>,
)
