export function readEncryptionIds(input: string) {
  const ids = input
    .trim()
    .split(/[\s,]+/)
    .filter(Boolean)
    .map((token) => token.split(/[?#]/)[0].replace(/\/$/, '').split('/').at(-1)?.toLowerCase() ?? '');
  const invalid = ids.some((id) => !/^[\da-f]{8}(?:-[\da-f]{4}){3}-[\da-f]{12}$/.test(id));
  return { ids: [...new Set(ids)].sort(), invalid };
}
