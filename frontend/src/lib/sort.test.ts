// 排序纯函数单元测试
import { describe, it, expect } from 'vitest';
import { sortStocks } from './sort';
import type { StockItem } from '../api/stocks';

function makeStock(over: Partial<StockItem> & { code: string }): StockItem {
  return {
    name: '测试',
    price: null,
    change_pct: null,
    pe: null,
    pb: null,
    roe: null,
    revenue_growth: null,
    profit_growth: null,
    gross_margin: null,
    dividend_yield: null,
    market_cap: null,
    industry: null,
    total_score: null,
    quality_score: null,
    dividend_score: null,
    value_score: null,
    growth_score: null,
    momentum_score: null,
    rank: null,
    ...over,
  };
}

describe('sortStocks', () => {
  const stocks = [
    makeStock({ code: 'A', total_score: 88, name: '乙' }),
    makeStock({ code: 'B', total_score: 95, name: '甲' }),
    makeStock({ code: 'C', total_score: null, name: '丙' }), // 缺失值排最后
  ];

  it('按数值升序排列', () => {
    const sorted = sortStocks(stocks, 'total_score', true);
    expect(sorted.map(s => s.code)).toEqual(['A', 'B', 'C']);
  });

  it('按数值降序排列', () => {
    const sorted = sortStocks(stocks, 'total_score', false);
    expect(sorted.map(s => s.code)).toEqual(['B', 'A', 'C']);
  });

  it('null 值无论升降序都排最后', () => {
    const asc = sortStocks(stocks, 'total_score', true);
    const desc = sortStocks(stocks, 'total_score', false);
    expect(asc[2].code).toBe('C');
    expect(desc[2].code).toBe('C');
  });

  it('字符串按 localeCompare 排序', () => {
    const named = [
      makeStock({ code: 'X', name: 'banana' }),
      makeStock({ code: 'Y', name: 'apple' }),
      makeStock({ code: 'Z', name: 'cherry' }),
    ];
    const sorted = sortStocks(named, 'name', true);
    expect(sorted.map(s => s.code)).toEqual(['Y', 'X', 'Z']); // apple < banana < cherry
    const desc = sortStocks(named, 'name', false);
    expect(desc.map(s => s.code)).toEqual(['Z', 'X', 'Y']);
  });

  it('字段为 null 时返回原顺序副本', () => {
    const sorted = sortStocks(stocks, null, true);
    expect(sorted.map(s => s.code)).toEqual(['A', 'B', 'C']);
  });

  it('不修改原数组', () => {
    const original = [...stocks];
    sortStocks(stocks, 'total_score', false);
    expect(stocks).toEqual(original);
  });
});
