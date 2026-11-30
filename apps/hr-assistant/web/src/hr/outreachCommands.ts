export function isOutreachRequest(text: string) {
  const value = text.normalize('NFKC').trim();
  if (/보내지\s*마|전송하지\s*마|발송하지\s*마|(?:전송|발송|작성)\s*(?:방법|절차)|어떻게\s*(?:보내|전송)/.test(value)) return false;
  return /이?\s*메일|\b(?:e-?mail|gmail)\b/i.test(value)
    && /보내\s*(?:줘|주세요|줄래)|(?:전송|발송|전달|작성|정리)\s*(?:해\s*)?(?:줘|주세요|줄래)|초안/.test(value);
}
