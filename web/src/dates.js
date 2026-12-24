// Dates as a reader writes them: "23 December 2026", and a month alone as "Nov 2026". Anything else is shown as it is.
const MONTHS = ['January', 'February', 'March', 'April', 'May', 'June', 'July', 'August', 'September', 'October', 'November', 'December'];

export function dayText(s) {
  const m = /^(\d{4})-(\d\d)-(\d\d)(?:$|[T ])/.exec(String(s || ''));
  const name = m && MONTHS[Number(m[2]) - 1];
  return name ? `${Number(m[3])} ${name} ${m[1]}` : String(s || '');
}

export function monthText(s) {
  const m = /^(\d{4})-(\d\d)/.exec(String(s || ''));
  const name = m && MONTHS[Number(m[2]) - 1];
  return name ? `${name.slice(0, 3)} ${m[1]}` : String(s || '');
}
