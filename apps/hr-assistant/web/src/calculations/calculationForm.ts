export interface CommonValues {
  as_of: string
  monthly_ordinary_wage: string | null
  ordinary_wage_confirmed: boolean
}
export interface WorkDayValues {
  worked_on: string | null
  day_type: 'workday' | 'holiday' | null
  actual_minutes: number | null
  overtime_minutes: number | null
  night_minutes: number | null
}
export interface WorkFormValues extends CommonValues {
  kind: 'work'
  hourly_ordinary_wage?: string | null
  wage_reference_month: string
  week_start_weekday: number | null
  days: WorkDayValues[]
}
export interface LeaveFormValues extends CommonValues {
  kind: 'leave'
  mode: 'manual' | 'tenure'
  granted_days: string | null
  used_hours: string | null
  hire_date: string | null
  attendance: 'at_least_80' | 'below_80' | 'unknown'
  full_attendance_months: number | null
  wants_cash: boolean
}
export type CalculationFormValues = WorkFormValues | LeaveFormValues

export function timeForInput(minutes: number | null): string {
  return minutes == null ? '' : `${Math.floor(minutes / 60)}:${String(minutes % 60).padStart(2, '0')}`
}

export function minutesFromInput(text: string, label: string, maximum = 1440): number | null {
  const value = text.trim()
  if (!value) return null
  let minutes: number
  const clock = /^(\d{1,2}):([0-5]\d)$/.exec(value)
  if (clock) minutes = Number(clock[1]) * 60 + Number(clock[2])
  else {
    const hours = /^(\d{1,2})(?:\.(\d{1,6}))?$/.exec(value)
    if (!hours) throw new Error(`${label}: 2:30처럼 시:분 또는 2.5처럼 시간으로 입력해 주세요.`)
    const fraction = hours[2] ?? ''
    const denominator = 10n ** BigInt(fraction.length)
    const numerator = BigInt(hours[1] + fraction) * 60n
    if (numerator % denominator) throw new Error(`${label}: 분 단위로 정확한 시간을 입력해 주세요. 시간을 반올림하지 않았어요.`)
    minutes = Number(numerator / denominator)
  }
  if (minutes > maximum) throw new Error(`${label}: ${maximum / 60}시간 이내로 입력해 주세요.`)
  return minutes
}

export function usedHours(value: string, unit: 'days' | 'hours'): string | null {
  if (!value.trim()) return null
  const match = /^(\d+)(?:\.(\d{1,4}))?$/.exec(value.trim())
  if (!match) throw new Error('사용 연차는 0 이상의 일수 또는 시간으로 입력해 주세요.')
  const fraction = match[2] ?? ''
  const scale = 10n ** BigInt(fraction.length)
  const total = BigInt(match[1] + fraction) * (unit === 'days' ? 8n : 1n)
  const remainder = String(total % scale).padStart(fraction.length, '0').replace(/0+$/, '')
  return String(total / scale) + (remainder ? '.' + remainder : '')
}
