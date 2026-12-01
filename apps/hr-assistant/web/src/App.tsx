import { lazy, Suspense } from 'react'
import {ReferenceDataBoundary} from './hr/ReferenceDataBoundary'
import { BrowserRouter, Navigate, Route, Routes } from 'react-router-dom'

const HrPortalApp = lazy(() =>
  import('./hr/HrPortalApp').then((module) => ({ default: module.HrPortalApp })),
)
const CareersPage = lazy(() => import('./hr/CareersPage'))

export function App() {
  return (
    <BrowserRouter>
      <ReferenceDataBoundary>
      <Routes>
        <Route path="/careers/:noticeId?" element={
          <Suspense fallback={<div className="p-8" role="status">채용 홈페이지를 준비하고 있어요…</div>}>
            <CareersPage />
          </Suspense>
        } />
        <Route
          path="/hr/*"
          element={
            <Suspense fallback={<div className="p-8" role="status">인사 업무 공간을 준비하고 있어요…</div>}>
              <HrPortalApp />
            </Suspense>
          }
        />
        <Route path="*" element={<Navigate replace to="/hr" />} />
      </Routes>
      </ReferenceDataBoundary>
    </BrowserRouter>
  )
}
