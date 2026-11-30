import type { CalculationKind } from './classifyCalculation'
import type { CalculationFormValues } from './calculationForm'
import type { CalculationDataQuery,CalculationDataSource } from './calculationData'

export interface CalculationRuleSource {id:string;title:string;section:string;text:string;text_sha256:string;source_file_sha256:string;origin_type:string;origin_chunk_ids:string[];source_url:string;original_url:string|null;native_layout?:{page:number}|null}
export interface CalculationRuleBasis {version:string;revision:string;source_mode:'VERIFIED_CHUNKS'|'PUBLIC_STATUTE_DEMO';status:string;application_note?:string;notice?:string;parameters:{key:string;label:string;value:string|number;unit:string;source_ids:string[]}[];sources:CalculationRuleSource[]}
export interface CalculationContext { kind: CalculationKind; messages: string[]; form_values?: CalculationFormValues;data_query?:CalculationDataQuery|null;data_revision?:string;rules_revision?:string }
export interface CalculationReply {
  kind: CalculationKind
  status: 'collecting' | 'confirmation' | 'calculated' | 'review_required' | 'cancelled'
  text: string
  question?: string
  next_field?: string | null
  input_accepted?: boolean
  form_values?: CalculationFormValues
  data_source?: CalculationDataSource
  rules_revision?: string
  rule_basis?: CalculationRuleBasis
  overtime_preview?: { minutes: number; reference_krw: number }
  missing: string[]
  summary: string[]
  choices: string[]
  notice: string
  llm_calls: 0
  input_storage: 'NONE'
  result?: {
    status: string
    reference_total_krw?: number
    per_allowance_rounding_total_krw?: number
    rounding_review_required?: boolean
    components?: Record<string, {minutes: number; amount: {display_krw: string}}>
    remaining_days?: string
    remaining_hours?: string
    conversion_amount_krw?: number | null
    balance_formula?: string
    allowance_formula?: string | null
    grant_formula?: string
    warnings: string[]
    rules: {formulae: Record<string,string>; sources: {id:string;title:string;section:string;summary:string}[]}
  }
}

export function acceptedCalculationMessages(messages: string[], reply: Pick<CalculationReply, 'input_accepted'>): string[] {
  return reply.input_accepted === false ? messages.slice(0, -1) : messages
}

