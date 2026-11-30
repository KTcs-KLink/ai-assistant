/** Download the authenticated draft while keeping the current chat open. */
export async function downloadFilledForm(href: string, fallback: string) {
  const response = await fetch(href, { credentials: 'same-origin' });
  if (!response.ok) {
    const problem = await response.json().catch(() => null);
    throw new Error(typeof problem?.detail === 'string' ? problem.detail : '작성한 원본을 가져오지 못했어요.');
  }
  const data = await response.blob();
  const filename = response.headers.get('Content-Disposition')?.match(/filename="([\w.-]+)"/)?.[1] ?? fallback;
  const url = URL.createObjectURL(data);
  const link = document.createElement('a');
  link.href = url;
  link.download = filename;
  document.body.append(link);
  link.click();
  link.remove();
  window.setTimeout(() => URL.revokeObjectURL(url), 30000);
}
