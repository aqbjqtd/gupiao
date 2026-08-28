import { useState, useEffect, useCallback, useRef } from 'react';
import { fetchStocks, fetchRefreshStatus, triggerRefresh, StockItem } from '../api/stocks';
import StockTable from '../components/StockTable';
import { sortStocks, SortField } from '../lib/sort';

export default function Home() {
  const [stocks, setStocks] = useState<StockItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [lastRefresh, setLastRefresh] = useState<string | null>(null);
  const [refreshing, setRefreshing] = useState(false);
  const [refreshMsg, setRefreshMsg] = useState<string | null>(null);
  const [sortField, setSortField] = useState<SortField>('rank');
  const [sortAsc, setSortAsc] = useState(true);
  const prevRunningRef = useRef(false);

  const loadStocks = useCallback(async () => {
    try {
      const data = await fetchStocks();
      setStocks(data);
      setError(null);
    } catch (e: any) {
      setError(e.message || '加载失败');
    } finally {
      setLoading(false);
    }
  }, []);

  const loadStatus = useCallback(async () => {
    try {
      const status = await fetchRefreshStatus();
      setLastRefresh(status.last_refresh);
      setRefreshing(status.is_running);
      // 刷新完成：重新拉取列表，让表格数据自动更新（含定时刷新场景）
      if (prevRunningRef.current && !status.is_running) {
        loadStocks();
        setRefreshMsg(null);
      }
      prevRunningRef.current = status.is_running;
    } catch (_) {}
  }, [loadStocks]);

  const handleRefresh = useCallback(async () => {
    if (refreshing) return;
    setRefreshMsg(null);
    try {
      const res = await triggerRefresh();
      await loadStatus();
      // 展示后端状态消息（如冷却提示），刷新中由按钮态体现
      if (res?.status?.message) setRefreshMsg(res.status.message);
    } catch (e: any) {
      setRefreshMsg(e.message || '刷新失败');
    }
  }, [refreshing, loadStatus]);

  useEffect(() => {
    loadStocks();
    loadStatus();
    const timer = setInterval(loadStatus, 5000);
    return () => clearInterval(timer);
  }, [loadStocks, loadStatus]);

  const handleSort = (field: SortField) => {
    if (sortField === field) {
      setSortAsc(!sortAsc);
    } else {
      setSortField(field);
      setSortAsc(true);
    }
  };

  // 排序（逻辑抽到 lib/sort.ts 便于单测）
  const sortedStocks = sortStocks(stocks, sortField, sortAsc);

  return (
    <div className="home-page">
      <div className="page-header">
        <div className="page-title">
          <h2>
            量化选股 · Top 20
            <span className="title-sub">
              （数据每个交易日 9:20/11:30/14:30 自动更新
              {lastRefresh && <>, 最近更新：{lastRefresh}</>}）
            </span>
          </h2>
          <button
            className="refresh-btn"
            onClick={handleRefresh}
            disabled={refreshing}
          >
            {refreshing ? '刷新中…' : '刷新数据'}
          </button>
        </div>
        <div className="holding-hint">
          <span className="hint-icon">📊</span>
          五维权重：质量35% + 分红20% + 估值20%（价值投资占75%）
          — 适合中长期持有（1～6个月）
        </div>
      </div>

      {error && <div className="error-banner">⚠️ {error}</div>}
      {refreshMsg && <div className="refresh-msg">ℹ️ {refreshMsg}</div>}

      {loading ? (
        <div className="loading">加载中……</div>
      ) : (
        <StockTable
          stocks={sortedStocks}
          sortField={sortField}
          sortAsc={sortAsc}
          onSort={handleSort}
        />
      )}
    </div>
  );
}
