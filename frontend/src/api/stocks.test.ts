// API 封装层测试（mock fetch，不发真实请求）
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { fetchStocks, fetchStockDetail, fetchKline, fetchRefreshStatus, triggerRefresh } from './stocks';

describe('stocks api', () => {
  const fetchMock = vi.fn();

  beforeEach(() => {
    globalThis.fetch = fetchMock;
  });

  afterEach(() => {
    fetchMock.mockReset();
  });

  it('fetchStocks 成功解析 JSON', async () => {
    fetchMock.mockResolvedValue({
      ok: true,
      json: async () => [{ code: '600001', name: '测试' }],
    } as unknown as Response);

    const data = await fetchStocks();
    expect(data).toEqual([{ code: '600001', name: '测试' }]);
    expect(fetchMock).toHaveBeenCalledWith('/api/stocks', undefined);
  });

  it('非 2xx 响应抛出 HTTP 错误', async () => {
    fetchMock.mockResolvedValue({
      ok: false,
      status: 500,
      statusText: 'Internal Server Error',
    } as unknown as Response);

    await expect(fetchStocks()).rejects.toThrow('HTTP 500');
  });

  it('fetchKline 携带 months 查询参数', async () => {
    fetchMock.mockResolvedValue({
      ok: true,
      json: async () => ({ code: '600001', data: [] }),
    } as unknown as Response);

    await fetchKline('600001', 6);
    expect(fetchMock).toHaveBeenCalledWith('/api/stocks/600001/kline?months=6', undefined);
  });

  it('triggerRefresh 使用 POST 方法', async () => {
    fetchMock.mockResolvedValue({
      ok: true,
      json: async () => ({ message: '刷新任务已启动' }),
    } as unknown as Response);

    await triggerRefresh();
    expect(fetchMock).toHaveBeenCalledWith(
      '/api/refresh',
      expect.objectContaining({ method: 'POST' }),
    );
  });

  it('fetchRefreshStatus 返回状态结构', async () => {
    fetchMock.mockResolvedValue({
      ok: true,
      json: async () => ({ is_running: false, last_refresh: null, message: '' }),
    } as unknown as Response);

    const status = await fetchRefreshStatus();
    expect(status.is_running).toBe(false);
  });

  it('fetchStockDetail 拼接 code 路径', async () => {
    fetchMock.mockResolvedValue({
      ok: true,
      json: async () => ({ code: '600001', name: '测试' }),
    } as unknown as Response);

    await fetchStockDetail('600001');
    expect(fetchMock).toHaveBeenCalledWith('/api/stocks/600001', undefined);
  });
});
