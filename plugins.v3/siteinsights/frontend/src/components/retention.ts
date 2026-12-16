import type { Retention, Site } from '../model';

export const stateLabels = {
  overdue: '未保号',
  ok: '未保号',
  pending: '待确认',
  exempt: '已保号',
  unconfigured: '未配置',
  disabled: '已停用',
} satisfies Record<Retention['state'], string>;

export function ruleLink(raw: string) {
  try {
    const url = new URL(raw);
    if (url.protocol === 'https:' && !url.username && !url.password) return url.href;
  } catch {
    return undefined;
  }
}

// 只按快照给出的状态排序，不用浏览器日期重新计算天数。
const priority = {
  overdue: 0,
  pending: 1,
  ok: 2,
  exempt: 3,
  unconfigured: 4,
  disabled: 5,
};
export function urgentFirst(a: Site, b: Site) {
  const left = a.retention,
    right = b.retention;
  if (!left || !right) return Number(!!right) - Number(!!left);
  return (
    priority[left.state] - priority[right.state] ||
    (right.elapsed ?? -1) - (left.elapsed ?? -1) ||
    0
  );
}

export function notExempt(s: Site) {
  return !!s.retention && (s.retention.state === 'overdue' || s.retention.state === 'ok');
}

export function needsLogin(s: Site) {
  return s.retention?.state === 'overdue';
}
