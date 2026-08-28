import { useState, useEffect } from 'react';
import { useParams, Link } from 'react-router-dom';
import {
  fetchStockDetail,
  fetchKline,
  fetchFinancials,
  StockDetail,
  KlineResponse,
  FinancialHistoryItem,
} from '../api/stocks';
import StockCard from '../components/StockCard';
import KLineChart from '../components/KLineChart';
import { echarts } from '../lib/echarts';
import type { EChartsType, EChartsOption } from '../lib/echarts';
import { useRef, useCallback } from 'react';

function fmtAmount(val: number | null): string {
  if (val === null || val === undefined) return '—';
  const abs = Math.abs(val);
  if (abs >= 1e8) return `${(val / 1e8).toFixed(2)}亿`;
  if (abs >= 1e4) return `${(val / 1e4).toFixed(2)}万`;
  return val.toFixed(2);
}

export default function StockDetailPage() {
  const { code } = useParams<{ code: string }>();
  const [detail, setDetail] = useState<StockDetail | null>(null);
  const [kline, setKline] = useState<KlineResponse | null>(null);
  const [months, setMonths] = useState(12);
  const [financials, setFinancials] = useState<FinancialHistoryItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [klineLoading, setKlineLoading] = useState(false);
  const [finLoading, setFinLoading] = useState(true);
  const radarRef = useRef<HTMLDivElement>(null);
  const radarInstance = useRef<EChartsType | null>(null);

  // 组件卸载时释放 echarts 实例，避免路由切换后内存累积
  useEffect(() => {
    return () => {
      radarInstance.current?.dispose();
      radarInstance.current = null;
    };
  }, []);

  useEffect(() => {
    if (!code) return;
    setLoading(true);
    fetchStockDetail(code)
      .then(setDetail)
      .catch(() => {})
      .finally(() => setLoading(false));
  }, [code]);

  useEffect(() => {
    if (!code) return;
    setKlineLoading(true);
    fetchKline(code, months)
      .then(setKline)
      .catch(() => {})
      .finally(() => setKlineLoading(false));
  }, [code, months]);

  // 财务历史异步加载，不影响详情页首屏渲染
  useEffect(() => {
    if (!code) return;
    setFinLoading(true);
    fetchFinancials(code)
      .then(setFinancials)
      .catch(() => setFinancials([]))
      .finally(() => setFinLoading(false));
  }, [code]);

  // 雷达图
  useEffect(() => {
    if (!detail || !radarRef.current) return;

    if (!radarInstance.current) {
      radarInstance.current = echarts.init(radarRef.current);
    }
    const chart = radarInstance.current;

    const maxScore = 100;
    const option: EChartsOption = {
      backgroundColor: 'transparent',
      radar: {
        indicator: [
          { name: '质量', max: maxScore },
          { name: '分红', max: maxScore },
          { name: '估值', max: maxScore },
          { name: '成长', max: maxScore },
          { name: '动量', max: maxScore },
        ],
        axisName: { color: '#e0e0e0', fontSize: 12, fontFamily: 'Noto Sans SC, sans-serif' },
        splitArea: { areaStyle: { color: ['rgba(240,185,11,0.02)', 'rgba(240,185,11,0.04)'] } },
        axisLine: { lineStyle: { color: '#333' } },
        splitLine: { lineStyle: { color: '#333' } },
      },
      series: [
        {
          type: 'radar',
          data: [
            {
              value: [
                detail.quality_score ?? 0,
                detail.dividend_score ?? 0,
                detail.value_score ?? 0,
                detail.growth_score ?? 0,
                detail.momentum_score ?? 0,
              ],
              name: '评分',
              areaStyle: { color: 'rgba(240,185,11,0.25)' },
              lineStyle: { color: '#F0B90B', width: 2 },
              itemStyle: { color: '#F0B90B' },
            },
          ],
        },
      ],
    };
    chart.setOption(option, true);

    const handleResize = () => chart.resize();
    window.addEventListener('resize', handleResize);
    return () => window.removeEventListener('resize', handleResize);
  }, [detail]);

  if (loading) {
    return <div className="loading">加载中……</div>;
  }

  if (!detail) {
    return <div className="error-banner">股票不存在或加载失败</div>;
  }

  return (
    <div className="detail-page">
      <div className="breadcrumb">
        <Link to="/">首页</Link> &gt; <span>{code}</span>
      </div>

      <StockCard stock={detail} />

      {/* 五维雷达图 */}
      <div className="radar-section">
        <h3>五维评分</h3>
        <div ref={radarRef} className="radar-chart" />
      </div>

      {/* 财务数据（异步加载，置于 K 线之前） */}
      {finLoading ? (
        <div className="loading">财务数据加载中……</div>
      ) : financials.length > 0 ? (
        <div className="financial-section">
          <h3>财务数据（最近年报）</h3>
          <div className="table-wrapper">
            <table className="stock-table">
              <thead>
                <tr>
                  <th>季度</th>
                  <th>营收</th>
                  <th>净利润</th>
                  <th>ROE%</th>
                  <th>毛利率%</th>
                  <th>营收增速%</th>
                  <th>利润增速%</th>
                </tr>
              </thead>
              <tbody>
                {financials.map((f: FinancialHistoryItem, i: number) => (
                  <tr key={i}>
                    <td>{f.quarter || '—'}</td>
                    <td className="mono">{fmtAmount(f.revenue)}</td>
                    <td className="mono">{fmtAmount(f.profit)}</td>
                    <td className="mono">{f.roe?.toFixed(2) ?? '—'}</td>
                    <td className="mono">{f.gross_margin?.toFixed(2) ?? '—'}</td>
                    <td className="mono">{f.revenue_growth?.toFixed(2) ?? '—'}</td>
                    <td className="mono">{f.profit_growth?.toFixed(2) ?? '—'}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      ) : null}

      {/* K 线 */}
      {klineLoading ? (
        <div className="loading">K 线加载中……</div>
      ) : kline && kline.data ? (
        <KLineChart
          data={kline.data}
          months={months}
          onMonthsChange={setMonths}
        />
      ) : (
        <div className="error-banner">K 线数据加载失败</div>
      )}
    </div>
  );
}
