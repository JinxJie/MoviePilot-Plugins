import type { Retention, Site } from '../model';

export const stateLabels = {
  overdue: '已逾期',
  today: '今日到期',
  soon: '即将到期',
  pending: '待确认',
  ok: '正常',
  exempt: '已豁免',
  unconfigured: '未配置',
  disabled: '已停用',
} satisfies Record<Retention['state'], string>;

export function retentionTone(state: Retention['state']) {
  if (state === 'overdue' || state === 'today') return 'si-neg';
  if (state === 'soon' || state === 'pending') return 'si-warn';
  return state === 'ok' ? 'si-pos' : 'si-muted';
}

export function ruleLink(raw: string) {
  try {
    const url = new URL(raw);
    if (url.protocol === 'https:' && !url.username && !url.password) return url.href;
  } catch {
    return undefined;
  }
}

export function retentionLabel(r: Retention, privacy?: boolean) {
  return privacy || !r.label ? stateLabels[r.state] : r.label;
}

// 只按快照给出的状态排序，不用浏览器日期重新计算到期日。
const priority = {
  overdue: 0,
  today: 1,
  soon: 2,
  pending: 3,
  ok: 4,
  exempt: 5,
  unconfigured: 6,
  disabled: 7,
};
export function urgentFirst(a: Site, b: Site) {
  const left = a.retention,
    right = b.retention;
  if (!left || !right) return Number(!!right) - Number(!!left);
  return (
    priority[left.state] - priority[right.state] ||
    (left.remaining ?? Infinity) - (right.remaining ?? Infinity) ||
    0
  );
}

export function needsLogin(s: Site) {
  return !!s.retention && priority[s.retention.state] <= priority.soon;
}
