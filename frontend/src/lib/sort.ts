// 表格排序纯函数（从 Home.tsx 抽出，便于单测）
import type { StockItem } from '../api/stocks';

export type SortField = keyof StockItem | null;

/**
 * 对股票列表排序。
 * - null/undefined 值排到最后（升序时也最后）
 * - 字符串按 localeCompare，数值按 Number 差值
 * - 不修改原数组（返回新数组）
 */
export function sortStocks(
  stocks: StockItem[],
  field: SortField,
  asc: boolean,
): StockItem[] {
  if (!field) return [...stocks];
  const sorted = [...stocks];
  sorted.sort((a, b) => {
    const aVal = a[field];
    const bVal = b[field];
    if (aVal === null || aVal === undefined) return 1;
    if (bVal === null || bVal === undefined) return -1;
    if (typeof aVal === 'string' && typeof bVal === 'string') {
      return asc ? aVal.localeCompare(bVal) : bVal.localeCompare(aVal);
    }
    const diff = Number(aVal) - Number(bVal);
    return asc ? diff : -diff;
  });
  return sorted;
}
