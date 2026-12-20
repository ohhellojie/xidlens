const months = 'Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec'.split(' ');

// Keep the source clock and time zone. CST alone does not identify a UTC offset.
export function collectionTime(raw = '') {
  if (!raw) return '';
  const match = raw.trim().match(/^(?:(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun)\s+)?([A-Za-z]{3})\s+(\d{1,2})\s+(\d{1,2}):([0-5]\d):([0-5]\d)(?:\s+(AM|PM))?(?:\s+([A-Z]{2,6}|[+-]\d{4}))?\s+(\d{4})$/);
  if (!match) return raw;
  const [, name, day, hour, minute, second, period, zone, year] = match;
  const month = months.indexOf(name) + 1;
  if (!month || +day < 1 || +day > new Date(Date.UTC(+year, month, 0)).getUTCDate()) return raw;
  if (period ? +hour < 1 || +hour > 12 : +hour > 23) return raw;
  const hours = period ? +hour % 12 + (period === 'PM' ? 12 : 0) : +hour;
  const pad = n => String(n).padStart(2, '0');
  const date = [year, pad(month), pad(day)].join('-');
  return [date, [pad(hours), minute, second].join(':'), zone].filter(Boolean).join(' ');
}
