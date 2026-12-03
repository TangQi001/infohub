import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import App from './App'
import { AuthGate } from './components/Auth'
import MemberApp from './components/MemberApp'
import './index.css'
import { startNativeChromeSync } from './lib/nativeApp'

startNativeChromeSync()

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <AuthGate admin={() => <App />} member={() => <MemberApp />} />
  </StrictMode>,
)
