import { type Metric, type Site, series, sum, value } from '../model';

export const labels: Record<Metric, string> = {
  up: '上传',
  down: '下载',
  net: '净上传',
  both: '上传与下载',
  size: '做种体积',
  seeding: '做种数量',
  ratio: '分享率',
  bonus: '积分',
};
export const metrics = Object.keys(labels) as Metric[];
export const colors = [
  'var(--blue)',
  'var(--purple)',
  'var(--green)',
  'var(--orange)',
  'var(--red)',
];

type Samples = (number | null)[];

export function isFlow(metric: Metric) {
  return metric === 'up' || metric === 'down' || metric === 'net';
}

export function summarize(samples: Samples, metric: Metric) {
  const valid = samples.filter((n): n is number => n !== null);
  return {
    total: isFlow(metric) ? sum(samples) : (samples.at(-1) ?? null),
    count: valid.length,
    mean: valid.length ? valid.reduce((a, b) => a + b, 0) / valid.length : null,
    peak: valid.length ? Math.max(...valid) : null,
  };
}

// Keep the model's aggregation semantics, including weighted ratios. Count reporting sites separately.
export function daily(sites: Site[], days: string[], metric: Metric) {
  const coverage = new Map<string, number>();
  for (const site of sites) {
    for (const point of site.history) {
      const usable =
        metric === 'ratio'
          ? point.upload !== null && point.download !== null
          : value(point, metric) !== null;
      if (usable) coverage.set(point.day, (coverage.get(point.day) ?? 0) + 1);
    }
  }
  const samples = series(sites, days, metric);
  const counts = days.map((day, i) => (samples[i] === null ? 0 : (coverage.get(day) ?? 0)));
  const partial = counts.filter((n, i) => samples[i] !== null && n < sites.length).length;
  return { samples, counts, partial, ...summarize(samples, metric) };
}

export function indexAt(fraction: number, count: number) {
  return Math.min(count - 1, Math.max(0, Math.floor(fraction * count)));
}

export function dateTicks(days: string[]) {
  if (days.length < 2) return days;
  return days.length < 4
    ? [days[0], days[days.length - 1]]
    : [days[0], days[Math.floor(days.length / 2)], days[days.length - 1]];
}

// Coordinates are percentages of the plot. Each sample occupies the centre of one day.
export function plot(rows: Samples[], bars = false) {
  const valid = rows.flat().filter((n): n is number => n !== null);
  const min = Math.min(...valid, ...(bars || !valid.length ? [0] : []));
  const max = Math.max(...valid, ...(bars || !valid.length ? [0] : []));
  const y = (n: number) => (max === min ? 50 : 96 - (92 * (n - min)) / (max - min));
  const zero = y(0);
  const lines = rows.map((samples) => {
    let path = '';
    const points = samples.flatMap((n, i) => {
      if (n === null) return [];
      const x = ((i + 0.5) * 100) / samples.length;
      const top = y(n);
      const start = samples[i - 1] == null;
      const end = samples[i + 1] == null;
      if (!bars) path += `${start ? 'M' : 'L'}${x.toFixed(3)} ${top.toFixed(3)}`;
      return [{ i, x, y: top, n, marker: start || end || samples.length <= 14 }];
    });
    return { path, points };
  });
  return { min, max, zero, lines, empty: !valid.length };
}

// Use UTC calendar arithmetic so a DST transition never duplicates or skips a day.
export function calendar(today: string, length: 365 | 366 = 365) {
  const end = new Date(`${today}T00:00:00Z`);
  if (!Number.isFinite(end.getTime())) return { days: [] as string[], offset: 0 };
  const cursor = new Date(end);
  cursor.setUTCDate(end.getUTCDate() - length + 1);
  const offset = (cursor.getUTCDay() + 6) % 7;
  const days: string[] = [];
  while (cursor <= end) {
    days.push(cursor.toISOString().slice(0, 10));
    cursor.setUTCDate(cursor.getUTCDate() + 1);
  }
  return { days, offset };
}

export function efficiency(site: Site, days: Set<string>) {
  let uploaded = 0,
    volume = 0,
    count = 0;
  for (const p of site.history) {
    if (!days.has(p.day) || p.up === null || p.size === null || p.size <= 0) continue;
    uploaded += p.up;
    volume += p.size;
    count++;
  }
  return { site, count, perTiB: volume ? (uploaded / volume) * 2 ** 40 : null };
}
