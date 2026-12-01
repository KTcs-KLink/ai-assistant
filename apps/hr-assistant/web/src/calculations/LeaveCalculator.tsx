import { useEffect, useRef, useState } from 'react'
import { Calculator, X } from 'lucide-react'
import { API_BASE_URL } from '../api/client'
import './leave-calculator.css'
import { type CalculationKind } from './classifyCalculation'
export { calculationKind, isLeaveCalculationQuestion, type CalculationKind } from './classifyCalculation'

export function LeaveCalculatorDialog({ open, onClose, kind = 'leave' }: { open: boolean; onClose: () => void; kind?: CalculationKind }) {
  const dialog = useRef<HTMLDialogElement>(null)
  useEffect(() => {
    if (open && !dialog.current?.open) dialog.current?.showModal()
  }, [open])
  if (!open) return null
  const work = kind === 'work'
  const title = work ? '연장·야간·휴일근무수당 직접 입력 계산' : '연차·연차수당 직접 입력 계산'
  const url = `${API_BASE_URL}/${work ? 'work-allowance-calculator' : 'leave-calculator'}`
  return (
    <dialog ref={dialog} className="kl-leave-dialog" onClose={onClose} aria-labelledby="leave-dialog-title">
      <div className="kl-leave-dialog-heading">
        <strong id="leave-dialog-title">{title}</strong>
        <button type="button" aria-label="계산기 닫기" onClick={onClose}><X size={19} /></button>
      </div>
      <iframe title={work ? '연장·야간·휴일근무수당 계산 입력' : '연차·연차수당 계산 입력'} src={url} referrerPolicy="no-referrer" />
      <p>계산 서버 연결이 어려우면 <a href={url} target="_blank" rel="noreferrer">계산기를 새 창에서 열어 주세요.</a></p>
    </dialog>
  )
}

export function LeaveCalculatorLauncher({ kind = 'leave' }: { kind?: CalculationKind }) {
  const [open, setOpen] = useState(false)
  return <>
    <button type="button" className="kl-leave-launcher" onClick={() => setOpen(true)}><Calculator size={16} />{kind === 'work' ? '근무수당 계산' : '연차·수당 계산'}</button>
    <LeaveCalculatorDialog open={open} kind={kind} onClose={() => setOpen(false)} />
  </>
}
