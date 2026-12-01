import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { AudioMarkdownRenderer } from '../../../../components/AudioMarkdownRenderer';
import { ExecutiveMonthlyBriefing } from '../ExecutiveMonthlyBriefing';

describe('ExecutiveMonthlyBriefing & AudioMarkdownRenderer', () => {
  it('renders Decision First section, 3 tabular KPI cards, and collapsed supporting table', () => {
    render(
      <ExecutiveMonthlyBriefing
        overview={{
          status: 'healthy',
          integrity_score: 94,
          errors_24h: 0,
          cost_24h: 0.02,
          active_agents: [],
          rag: { status: 'healthy', details: {} },
          knowledge_stats: { total_nodes: 120, total_chunks: 450 },
          timestamp: '2026-12-01T00:00:00Z',
        }}
        aiStats={{
          total_monthly_usd: 0.76,
          total_monthly_tokens: 1727471,
          burn_trend: [{ date: '11-01', cost: 0.21 }, { date: '12-01', cost: 0.76 }],
        }}
        knowledgeRoi={{
          trend: [{ date: '11-01', conversion: 18 }, { date: '12-01', conversion: 72 }],
        }}
        slaReliability={{ trend: [{ date: '12-01', rate: 99.8 }] }}
        alerts={[]}
        approvals={{ blogs: [{ id: 'b1' }], leads: [{ id: 'l1' }] }}
      />
    );

    expect(screen.getByText(/總經理待拍板決策/)).toBeInTheDocument();
    expect(screen.getByText('2 筆')).toBeInTheDocument();
    expect(screen.getByText('$0.76')).toBeInTheDocument();
    expect(screen.getByText('99.8%')).toBeInTheDocument();

    // Supporting table is collapsed by default
    expect(screen.queryByText('系統健康評分')).not.toBeInTheDocument();

    const toggleBtn = screen.getByRole('button', { name: /展開佐證數據明細/ });
    expect(toggleBtn).toHaveAttribute('aria-expanded', 'false');
    fireEvent.click(toggleBtn);
    expect(toggleBtn).toHaveAttribute('aria-expanded', 'true');
    expect(screen.getByText('系統健康評分')).toBeInTheDocument();
    expect(screen.getByText('94%')).toBeInTheDocument();
  });

  it('renders GFM Markdown tables cleanly in AudioMarkdownRenderer', () => {
    const md = '| 指標 | 數值 |\n| --- | ---: |\n| 合格潛客 | 31 家 |';
    const { container } = render(<AudioMarkdownRenderer content={md} />);
    expect(container.querySelector('table')).not.toBeNull();
    expect(screen.getByText('合格潛客')).toBeInTheDocument();
    expect(screen.getByText('31 家')).toBeInTheDocument();
  });
});
