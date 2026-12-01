import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { StrictMode, useEffect, useState } from 'react'
import { createRoot } from 'react-dom/client'
import { BrowserRouter, Route, Routes } from 'react-router-dom'
import { Toaster } from 'sonner'
import { Layout } from './components/Layout'
import DirectivesPage from './pages/DirectivesPage'
import InboxPage from './pages/InboxPage'
import LedgerPage from './pages/LedgerPage'
import MemoryPage from './pages/MemoryPage'
import RunDetailPage from './pages/RunDetailPage'
import RunsPage from './pages/RunsPage'
import SettingsPage from './pages/SettingsPage'
import WikiPage from './pages/WikiPage'
import './styles.css'

const qc = new QueryClient({ defaultOptions: { queries: { staleTime: 1000, refetchOnWindowFocus: false } } })

function App() {
  const [dark, setDark] = useState(document.documentElement.classList.contains('dark'))
  useEffect(() => {
    const obs = new MutationObserver(() => setDark(document.documentElement.classList.contains('dark')))
    obs.observe(document.documentElement, { attributes: true, attributeFilter: ['class'] })
    return () => obs.disconnect()
  }, [])
  return (
    <QueryClientProvider client={qc}>
      <Toaster position="bottom-right" theme={dark ? 'dark' : 'light'} richColors closeButton toastOptions={{ duration: 5000 }} />
      <BrowserRouter>
        <Layout>
          <Routes>
            <Route path="/" element={<InboxPage />} />
            <Route path="/runs" element={<RunsPage />} />
            <Route path="/runs/:id" element={<RunDetailPage />} />
            <Route path="/directives" element={<DirectivesPage />} />
            <Route path="/memory" element={<MemoryPage />} />
            <Route path="/wiki/*" element={<WikiPage />} />
            <Route path="/ledger" element={<LedgerPage />} />
            <Route path="/settings" element={<SettingsPage />} />
          </Routes>
        </Layout>
      </BrowserRouter>
    </QueryClientProvider>
  )
}

createRoot(document.getElementById('root')!).render(<StrictMode><App /></StrictMode>)
