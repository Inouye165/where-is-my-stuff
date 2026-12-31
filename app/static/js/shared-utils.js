/**
 * Shared Pure Helpers for Main App & Companion Handoff Pages (ARCH-08)
 */

export function isSafeHttpUrl(url) {
  return typeof url === 'string' && /^https?:\/\/[^/\s]+/i.test(url);
}

export function formatBytes(bytes) {
  const n = Number(bytes || 0);
  if (!n) return '';
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
  return `${(n / (1024 * 1024)).toFixed(1)} MB`;
}
