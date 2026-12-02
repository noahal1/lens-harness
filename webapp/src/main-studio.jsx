import React from 'react'
import ReactDOM from 'react-dom/client'
import { Theme } from '@radix-ui/themes'
import '@radix-ui/themes/styles.css'
import './studio.css'
import StudioApp from './StudioApp.jsx'

// Studio: React + Radix Themes port of web/studio.html. The wire protocol
// (POST /api/studio) and every feature surface are unchanged.
ReactDOM.createRoot(document.getElementById('root')).render(
  <Theme accentColor="teal" grayColor="slate" radius="medium" appearance="light">
    <StudioApp />
  </Theme>,
)
