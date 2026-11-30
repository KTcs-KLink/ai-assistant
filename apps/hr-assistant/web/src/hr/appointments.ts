const profileField = /^(?:(?:새\s*)?주소|(?:새\s*)?(?:연락처|전화번호)|(?:변경\s*|신청\s*)?사유|이유)\s*(?:[:=：]|은\s+|는\s+)/;

export function isProfileChangeInput(text: string, target?: string) {
  return target === 'employee:profile_change' && profileField.test(text.normalize('NFKC').trim())
    && !/[?？]\s*$/.test(text);
}

export function isAppointmentPolicyQuestion(text: string) {
  return /발령|보직|전보|전근|인사\s*이동|인사\s*정보|주소|연락처/.test(text)
    && /규정|절차|방법|조건|기준|기한|언제|필요\s*서류/.test(text)
    && !profileField.test(text.normalize('NFKC').trim());
}

export function isProfileChangeRequest(text: string) {
  if (profileField.test(text.normalize('NFKC').trim()) || isAppointmentPolicyQuestion(text)
    || /하지\s*마|말고|취소|철회/.test(text)) return false;
  return /(?:인사\s*정보|(?:내\s*)?주소|연락처).{0,33}(?:변경|수정).{0,15}(?:신청|작성|요청|초안|해\s*줘|하고\s*싶)/.test(text)
    || /(?:내\s*)?(?:주소|연락처)(?:를|을)?\s*바꿔\s*줘/.test(text);
}
