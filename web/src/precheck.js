// Client-side fast fail (not a security control; the server re-validates).
export const MAX_BYTES = 4 * 1024 * 1024;

// Returns null when fine, else {key} naming a message pair in en.json (key, key + '.fix').
export function precheck(name, bytes) {
  if (!/\.ddobuild$/i.test(name)) return { key: 'check.extension' };
  if (bytes.length < 1) return { key: 'check.empty' };
  if (bytes.length > MAX_BYTES) return { key: 'check.size' };
  const utf16 = (bytes[0] === 0xff && bytes[1] === 0xfe) || (bytes[0] === 0xfe && bytes[1] === 0xff);
  if (utf16 || bytes.indexOf(0) !== -1) return { key: 'check.binary' };
  return null;
}

// Cheap check on File.size before the file is read into memory.
export function precheckSize(name, size) {
  if (!/\.ddobuild$/i.test(name)) return { key: 'check.extension' };
  if (size === 0) return { key: 'check.empty' };
  if (size > MAX_BYTES) return { key: 'check.size' };
  return null;
}
