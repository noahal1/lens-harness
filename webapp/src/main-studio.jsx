import React from 'react'
import ReactDOM from 'react-dom/client'
import { Theme } from '@radix-ui/themes'
import '@radix-ui/themes/styles.css'
import './studio.css'
import StudioApp from './StudioApp.jsx'

// Studio: React + Radix Themes (the only studio page; the old single-file one
// is gone). The wire protocol is POST /api/studio.
ReactDOM.createRoot(document.getElementById('root')).render(
  <Theme accentColor="sky" grayColor="slate" radius="small" appearance="dark">
    <StudioApp />
  </Theme>,
)
