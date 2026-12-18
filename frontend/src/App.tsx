import { useQuery } from '@tanstack/react-query'
import { lazy, Suspense, useEffect, useState } from 'react'
import { Navigate, NavLink, Route, Routes, useLocation, useNavigate, useParams } from 'react-router-dom'
import { api } from './api'
import { DemoBanner } from './components/DemoBanner'
import { useEnvironment } from './hooks'
import { cx, Loading } from './ui'
import Landing from './pages/Landing'
import Dashboard from './pages/Dashboard'
import NewConversion from './pages/NewConversion'
import ProjectOverview from './pages/ProjectOverview'
import AnalysisPage from './pages/Analysis'
import ValidationPage from './pages/Validation'
import TestsPage from './pages/Tests'
import OptimizationPage from './pages/Optimization'
import ReportsPage from './pages/Reports'
import SettingsPage from './pages/Settings'
import ExperimentsPage from './pages/Experiments'

// Monaco is large; load the editor pages on demand.
const CodeGenPage = lazy(() => import('./pages/CodeGen'))
const ComparePage = lazy(() => import('./pages/Compare'))

export default function App() {
  return (
    <Routes>
      <Route path="/" element={<Landing />} />
      <Route path="/app/*" element={<Shell />} />
    </Routes>
  )
}

function NavItem({ to, children, end }: { to: string; children: React.ReactNode; end?: boolean }) {
  return (
    <NavLink
      to={to}
      end={end}
      className={({ isActive }) =>
        cx('block rounded px-2.5 py-1 text-[13px]', isActive ? 'bg-accent-soft font-medium text-accent' : 'text-ink-2 hover:bg-panel-2 hover:text-ink')
      }
    >
      {children}
    </NavLink>
  )
}

function Shell() {
  const loc = useLocation()
  const m = loc.pathname.match(/^\/app\/p\/(\d+)/)
  const pid = m ? Number(m[1]) : null
  // below the md breakpoint the sidebar is hidden behind a Menu button and closes on navigation
  const [open, setOpen] = useState(false)
  useEffect(() => setOpen(false), [loc.pathname])
  return (
    <div className="flex h-full flex-col md:flex-row">
      <div className="flex items-center justify-between border-b border-line bg-panel px-4 py-2 md:hidden">
        <span className="text-[14px] font-semibold">m2c</span>
        <button className="rounded border border-line-strong bg-white px-2.5 py-1 text-[13px]" aria-expanded={open} onClick={() => setOpen(!open)}>
          {open ? 'Close menu' : 'Menu'}
        </button>
      </div>
      <aside className={cx('w-full shrink-0 flex-col border-b border-line bg-panel md:flex md:w-56 md:border-r md:border-b-0', open ? 'flex' : 'hidden')}>
        <NavLink to="/" className="flex items-center gap-2 border-b border-line px-4 py-3">
          <img src="/favicon.svg" className="h-6 w-6" alt="" />
          <div className="leading-tight">
            <div className="text-[14px] font-semibold">m2c</div>
            <div className="text-[11.5px] text-ink-3">MATLAB to embedded C</div>
          </div>
        </NavLink>
        <nav className="flex-1 space-y-0.5 overflow-auto px-2 py-3">
          <NavItem to="/app" end>Dashboard</NavItem>
          <NavItem to="/app/new">New conversion</NavItem>
          <NavItem to="/app/experiments">Engineering reports</NavItem>
          <ProjectNav pid={pid} />
          <div className="pt-3" />
          <NavItem to="/app/settings">Settings</NavItem>
        </nav>
        <EnvFooter />
      </aside>
      <main className="min-w-0 flex-1 overflow-auto">
        <DemoBanner />
        <div className="mx-auto max-w-[1400px] px-4 py-5 md:px-7">
          <Suspense fallback={<Loading what="Loading editor" />}>
            <Routes>
              <Route index element={<Dashboard />} />
              <Route path="projects" element={<Navigate to="/app" replace />} />
              <Route path="new" element={<NewConversion />} />
              <Route path="settings" element={<SettingsPage />} />
              <Route path="experiments" element={<ExperimentsPage />} />
              <Route path="experiments/:id" element={<ExperimentsPage />} />
              <Route path="p/:id" element={<ProjectOverview />} />
              <Route path="p/:id/analysis" element={<AnalysisPage />} />
              <Route path="p/:id/code" element={<CodeGenPage />} />
              <Route path="p/:id/compare" element={<ComparePage />} />
              <Route path="p/:id/validation" element={<ValidationPage />} />
              <Route path="p/:id/tests" element={<TestsPage />} />
              <Route path="p/:id/optimization" element={<OptimizationPage />} />
              <Route path="p/:id/reports" element={<ReportsPage />} />
              <Route path="*" element={<NotFound />} />
            </Routes>
          </Suspense>
        </div>
      </main>
    </div>
  )
}

function ProjectNav({ pid }: { pid: number | null }) {
  const nav = useNavigate()
  const projects = useQuery({ queryKey: ['projects'], queryFn: api.projects })
  return (
    <div className="pt-4">
      <div className="px-2.5 pb-1 text-[12.5px] font-medium text-ink-2">Current project</div>
      <select
        className="mb-1.5 h-8 w-full rounded border border-line-strong bg-white px-1.5 text-[12.5px]"
        value={pid ?? ''}
        onChange={(e) => e.target.value && nav(`/app/p/${e.target.value}`)}
      >
        <option value="">Select a project…</option>
        {projects.data?.map((p) => (
          <option key={p.id} value={p.id}>
            {p.name}
          </option>
        ))}
      </select>
      {pid && (
        <div className="space-y-0.5">
          <NavItem to={`/app/p/${pid}`} end>Overview and sources</NavItem>
          <NavItem to={`/app/p/${pid}/analysis`}>MATLAB analysis</NavItem>
          <NavItem to={`/app/p/${pid}/code`}>Code generation</NavItem>
          <NavItem to={`/app/p/${pid}/compare`}>Code comparison</NavItem>
          <NavItem to={`/app/p/${pid}/tests`}>Test cases</NavItem>
          <NavItem to={`/app/p/${pid}/validation`}>Validation</NavItem>
          <NavItem to={`/app/p/${pid}/optimization`}>Optimization</NavItem>
          <NavItem to={`/app/p/${pid}/reports`}>Reports</NavItem>
        </div>
      )}
    </div>
  )
}

function EnvFooter() {
  const env = useEnvironment()
  const e = env.data
  return (
    <div className="border-t border-line px-4 py-2.5 text-[11.5px] leading-5 text-ink-2">
      {!e ? (
        <span className="text-ink-3">Checking tools…</span>
      ) : (
        <>
          <div>C compiler: {e.compiler.available ? 'available' : <span className="text-fail">missing</span>}</div>
          <div>MATLAB: {e.matlab.available ? e.matlab.version : <span className="text-warn">not available</span>}</div>
          <div>AI notes: {e.ai.available ? 'on' : 'off'}</div>
          <div className="text-ink-3">m2c {e.m2c}</div>
        </>
      )}
    </div>
  )
}

function NotFound() {
  const { id } = useParams()
  return <div className="py-10 text-ink-2">Page not found{id ? ` for project ${id}` : ''}.</div>
}
