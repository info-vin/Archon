import { render, screen, fireEvent } from '@testing-library/react';
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { EditorBody } from './EditorBody';

vi.mock('@/components/DiffViewer', () => ({
  default: ({ oldCode, newCode }: { oldCode: string; newCode: string }) => (
    <div data-testid="mock-diff-viewer" data-old={oldCode} data-new={newCode}>
      Diff: {oldCode} {'->'} {newCode}
    </div>
  ),
}));

vi.mock('@/components/common/AudioPlayer', () => ({
  AudioPlayer: ({ text }: { text: string }) => (
    <div data-testid="mock-audio-player">{text}</div>
  ),
}));

const createMockProps = () => ({
  activeSource: {
    id: '1',
    title: 'Collaborative AI Workflow',
    type: 'blog' as const,
    score: 100,
    summary: 'Test summary',
    date: '2026-05-24',
  },
  isGeneratingImage: false,
  title: 'My Article Title',
  content: '### Heading\n\nMy **content** text',
  onGenerateImage: vi.fn(),
  onTitleChange: vi.fn(),
  onContentChange: vi.fn(),
  onGenerateDm: vi.fn(),
  onRegenerateWithInstruction: vi.fn(),
});

describe('EditorBody Component (AI Asset Hub)', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it('should render a video element when previewUrl points to a video', () => {
    const videoUrl = '/assets/videos/auto_demos/marketing_demo.mp4';
    const { container } = render(
      <EditorBody {...createMockProps()} previewUrl={videoUrl} />
    );

    const video = container.querySelector('video');
    expect(video).toBeInTheDocument();
    expect(video).toHaveAttribute('src', videoUrl);
    expect(video).toHaveAttribute('controls');
    expect(video).toHaveAttribute('loop');
    expect(video?.muted).toBe(true);
    expect(container.querySelector('img')).not.toBeInTheDocument();
  });

  it('should render an image element when previewUrl points to an image', () => {
    const imageUrl = 'https://picsum.photos/seed/test/600/400';
    const { container } = render(
      <EditorBody {...createMockProps()} previewUrl={imageUrl} />
    );

    const img = container.querySelector('img');
    expect(img).toBeInTheDocument();
    expect(img).toHaveAttribute('src', imageUrl);
    expect(container.querySelector('video')).not.toBeInTheDocument();
  });

  it('renders Markdown preview by default with raw escape hatch collapsed, and expands inputs on click', () => {
    const props = createMockProps();
    render(<EditorBody {...props} previewUrl={null} />);

    // Default view shows rendered preview without raw textarea
    expect(screen.getByRole('heading', { name: 'My Article Title' })).toBeInTheDocument();
    expect(screen.queryByLabelText('Article content')).not.toBeInTheDocument();

    // Open raw-text escape hatch
    fireEvent.click(screen.getByRole('button', { name: /微調原文/ }));
    const titleInput = screen.getByLabelText('Article title');
    const contentInput = screen.getByLabelText('Article content');

    fireEvent.change(titleInput, { target: { value: 'New Title' } });
    fireEvent.change(contentInput, { target: { value: 'Updated Content' } });

    expect(props.onTitleChange).toHaveBeenCalledWith('New Title');
    expect(props.onContentChange).toHaveBeenCalledWith('Updated Content');
  });

  it('opens prompt-to-regenerate bar and invokes onRegenerateWithInstruction', () => {
    const props = createMockProps();
    render(<EditorBody {...props} previewUrl={null} />);

    fireEvent.click(screen.getByRole('button', { name: /下指令重生/ }));
    const input = screen.getByLabelText('Revision instruction');
    fireEvent.change(input, { target: { value: '語氣更口語，加入 14 天案例' } });
    fireEvent.click(screen.getByRole('button', { name: '執行重生' }));

    expect(props.onRegenerateWithInstruction).toHaveBeenCalledWith('語氣更口語，加入 14 天案例');
  });

  it('switches to DM tab, triggers onGenerateDm, and renders dmVariant when provided', () => {
    const props = createMockProps();
    const { rerender } = render(<EditorBody {...props} previewUrl={null} dmVariant="" />);

    fireEvent.click(screen.getByRole('tab', { name: '方案 B：DM / 開發信' }));
    fireEvent.click(screen.getByRole('button', { name: /一鍵生成配對 DM/ }));
    expect(props.onGenerateDm).toHaveBeenCalledTimes(1);

    rerender(<EditorBody {...props} previewUrl={null} dmVariant="Hi CTO, quick question about QA." />);
    expect(screen.getByText('Hi CTO, quick question about QA.')).toBeInTheDocument();
  });

  it('switches to Diff tab and passes oldCode and newCode to DiffViewer', () => {
    const props = createMockProps();
    render(
      <EditorBody
        {...props}
        previewUrl={null}
        previousContent="Old Draft v1"
        content="New Draft v2"
      />
    );

    fireEvent.click(screen.getByRole('tab', { name: '並排 Diff 比對' }));
    const diff = screen.getByTestId('mock-diff-viewer');
    expect(diff).toHaveAttribute('data-old', 'Old Draft v1');
    expect(diff).toHaveAttribute('data-new', 'New Draft v2');
  });
});
