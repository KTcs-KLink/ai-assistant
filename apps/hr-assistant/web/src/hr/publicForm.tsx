export const PUBLIC_FORMS = '/api/benefits/hr/work/public-forms/';

export interface PublicForm {
  kind: 'adapted' | 'reference' | 'statutory';
  title: string;
  note: string;
  asset_status?: 'fillable_original' | 'fillable_hwp' | 'fillable_xlsx' | 'conditional_original' | 'retained_original' | 'retained_reference' | 'reference_link' | 'unavailable';
  original?: { title: string; href: string; sha256: string } | null;
  links: { title: string; href: string; origin?: 'publisher' | 'retained_file' }[];
}

export function publicFormLabel(form?: PublicForm | null) {
  if (form?.asset_status === 'conditional_original') return '제도별 공개 원본';
  if (form?.asset_status === 'retained_original') return '공개 서식 원본';
  if (form?.asset_status === 'fillable_xlsx' || form?.asset_status === 'fillable_hwp' || form?.asset_status === 'fillable_original') return '보관 원본에 기입';
  if (form?.asset_status === 'retained_reference') return '보관 자료 참고';
  if (form?.asset_status === 'reference_link') return '게시처 링크 참고';
  if (form?.asset_status === 'unavailable') return '원본 확인 필요';
  if (!form) return '원본 미연결';
  return form?.kind === 'adapted' ? '공개 서식 기반'
    : form?.kind === 'statutory' ? '법정 신고 서식 참고' : '공개 자료 참고';
}

export function PublicFormEvidence({ form }: { form: PublicForm }) {
  const links = [...form.links.filter(link => link.origin === 'retained_file'),
    ...form.links.filter(link => link.origin !== 'retained_file')];
  return <div className="public-form-evidence">
    <strong>{form.title}</strong>
    <p>{form.note}</p>
    <ul>{links.filter(link => /^https:\/\/[^\s]+$/.test(link.href)
      || /^\/api\/benefits\/hr\/work\/public-forms\/[a-z0-9_]+$/.test(link.href)).map(link =>
      <li key={link.href}><a href={link.href} target="_blank" rel="noreferrer">{link.title}</a></li>)}</ul>
  </div>;
}
