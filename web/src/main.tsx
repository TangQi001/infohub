import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import App from './App'
import { AuthGate } from './components/Auth'
import MemberApp from './components/MemberApp'
import './index.css'

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <AuthGate admin={() => <App />} member={() => <MemberApp />} />
  </StrictMode>,
)
