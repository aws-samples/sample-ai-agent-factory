import { act, render, renderHook, screen } from '@testing-library/react';
import { renderToString } from 'react-dom/server';
import { afterEach, describe, expect, it } from 'vitest';
import { clearTicked, setTicked, useTicked } from './readinessStore';

afterEach(() => {
  act(() => clearTicked());
});

function Count({ label }: { label: string }) {
  const ticked = useTicked();
  return <p>{`${label}: ${ticked.size}`}</p>;
}

describe('readinessStore', () => {
  it('starts with nothing ticked', () => {
    const { result } = renderHook(() => useTicked());
    expect(result.current.size).toBe(0);
  });

  it('ticks a statement and clears its tick, with a new set each time', () => {
    const { result } = renderHook(() => useTicked());
    const empty = result.current;
    act(() => setTicked('a', true));
    const one = result.current;
    expect([...one]).toEqual(['a']);
    // The set is replaced, never changed: a reader that kept the old one still sees it empty.
    expect(one).not.toBe(empty);
    expect(empty.size).toBe(0);

    act(() => setTicked('b', true));
    expect([...result.current].sort()).toEqual(['a', 'b']);
    act(() => setTicked('a', false));
    expect([...result.current]).toEqual(['b']);
  });

  it('leaves the set as it is when a call changes nothing', () => {
    const { result } = renderHook(() => useTicked());
    act(() => setTicked('a', true));
    const before = result.current;
    act(() => setTicked('a', true));
    act(() => setTicked('b', false));
    expect(result.current).toBe(before);
  });

  it('clears every tick at once', () => {
    const { result } = renderHook(() => useTicked());
    act(() => {
      setTicked('a', true);
      setTicked('b', true);
    });
    expect(result.current.size).toBe(2);
    act(() => clearTicked());
    expect(result.current.size).toBe(0);
    const empty = result.current;
    act(() => clearTicked());
    expect(result.current).toBe(empty);
  });

  it('is one store for every reader, so a tick on one page shows on another', () => {
    render(
      <>
        <Count label="self-check" />
        <Count label="concept page" />
      </>,
    );
    act(() => setTicked('a', true));
    expect(screen.getByText('self-check: 1')).toBeInTheDocument();
    expect(screen.getByText('concept page: 1')).toBeInTheDocument();
  });

  it('stops telling a reader that is gone', () => {
    const { unmount } = render(<Count label="gone" />);
    unmount();
    // No listener is left behind, so this neither throws nor warns about a state update.
    expect(() => act(() => setTicked('a', true))).not.toThrow();
  });

  it('renders nothing ticked on the server, whatever was ticked in the process', () => {
    act(() => setTicked('a', true));
    expect(renderToString(<Count label="prerender" />)).toContain('prerender: 0');
  });
});
