import { act, render, screen } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { __resetElapsedTimerRegistryForTests, formatElapsed, useElapsedSeconds, useMeasuredDuration } from './activity-timer'
import { ActivityTimerText } from './activity-timer-text'

function Probe({ active, since, timerKey }: { active: boolean; since?: number; timerKey?: string }) {
  const elapsed = useElapsedSeconds(active, timerKey, since)

  return <span data-testid="elapsed">{elapsed}</span>
}

function DurationProbe({ active, timerKey }: { active: boolean; timerKey: string }) {
  const measured = useMeasuredDuration(active, timerKey)

  return <span data-testid="measured">{measured === null ? 'unknown' : measured}</span>
}

describe('useElapsedSeconds', () => {
  beforeEach(() => {
    vi.useFakeTimers()
    vi.setSystemTime(new Date('2026-01-01T00:00:00.000Z'))
    vi.spyOn(document, 'hasFocus').mockReturnValue(true)
    __resetElapsedTimerRegistryForTests()
  })

  afterEach(() => {
    vi.restoreAllMocks()
    vi.useRealTimers()
    __resetElapsedTimerRegistryForTests()
  })

  it('keeps elapsed time stable across remounts for the same key', () => {
    const first = render(<Probe active timerKey="tool:abc" />)

    act(() => {
      vi.advanceTimersByTime(5_000)
    })

    expect(screen.getByTestId('elapsed').textContent).toBe('5')

    first.unmount()

    act(() => {
      vi.advanceTimersByTime(3_000)
    })

    render(<Probe active timerKey="tool:abc" />)

    expect(screen.getByTestId('elapsed').textContent).toBe('8')
  })

  it('counts from an explicit epoch rather than mount time', () => {
    const mountedAt = Date.now()

    act(() => {
      vi.advanceTimersByTime(30_000)
    })

    render(<Probe active since={mountedAt + 28_000} />)

    expect(screen.getByTestId('elapsed').textContent).toBe('2')
  })

  it('re-anchors when the epoch moves', () => {
    const { rerender } = render(<Probe active since={Date.now()} />)

    act(() => {
      vi.advanceTimersByTime(10_000)
    })

    expect(screen.getByTestId('elapsed').textContent).toBe('10')

    rerender(<Probe active since={Date.now()} />)

    expect(screen.getByTestId('elapsed').textContent).toBe('0')
  })

  it('pauses UI ticks without focus and catches up immediately on return', () => {
    render(<Probe active timerKey="tool:background" />)
    vi.mocked(document.hasFocus).mockReturnValue(false)
    window.dispatchEvent(new Event('blur'))

    act(() => {
      vi.advanceTimersByTime(5_000)
    })
    expect(screen.getByTestId('elapsed').textContent).toBe('0')

    vi.mocked(document.hasFocus).mockReturnValue(true)
    act(() => window.dispatchEvent(new Event('focus')))
    expect(screen.getByTestId('elapsed').textContent).toBe('5')
  })
})

describe('useMeasuredDuration', () => {
  beforeEach(() => {
    vi.useFakeTimers()
    vi.setSystemTime(new Date('2026-01-01T00:00:00.000Z'))
    vi.spyOn(document, 'hasFocus').mockReturnValue(true)
    __resetElapsedTimerRegistryForTests()
  })

  afterEach(() => {
    vi.restoreAllMocks()
    vi.useRealTimers()
    __resetElapsedTimerRegistryForTests()
  })

  it('has nothing to report until it has watched something finish', () => {
    render(<DurationProbe active timerKey="reasoning:m1:0" />)

    act(() => {
      vi.advanceTimersByTime(4_000)
    })

    expect(screen.getByTestId('measured').textContent).toBe('unknown')
  })

  it('freezes the duration at the moment the thing finishes', () => {
    const { rerender } = render(<DurationProbe active timerKey="reasoning:m1:0" />)

    act(() => {
      vi.advanceTimersByTime(4_000)
    })

    rerender(<DurationProbe active={false} timerKey="reasoning:m1:0" />)

    expect(screen.getByTestId('measured').textContent).toBe('4')

    // Time keeps passing; the block is over and its duration must not creep up
    // with it.
    act(() => {
      vi.advanceTimersByTime(9_000)
    })

    expect(screen.getByTestId('measured').textContent).toBe('4')
  })

  // The thread virtualizes, so the component that watched a block finish is
  // usually gone by the time anyone scrolls back to read it.
  it('remembers the duration for a component that mounts after the fact', () => {
    const first = render(<DurationProbe active timerKey="reasoning:m1:0" />)

    act(() => {
      vi.advanceTimersByTime(6_000)
    })

    first.rerender(<DurationProbe active={false} timerKey="reasoning:m1:0" />)
    first.unmount()

    render(<DurationProbe active={false} timerKey="reasoning:m1:0" />)

    expect(screen.getByTestId('measured').textContent).toBe('6')
  })

  it('measures each key separately', () => {
    const first = render(<DurationProbe active timerKey="reasoning:m1:0" />)

    act(() => {
      vi.advanceTimersByTime(3_000)
    })

    first.rerender(<DurationProbe active={false} timerKey="reasoning:m1:0" />)
    first.unmount()

    const second = render(<DurationProbe active timerKey="reasoning:m1:7" />)

    act(() => {
      vi.advanceTimersByTime(2_000)
    })

    second.rerender(<DurationProbe active={false} timerKey="reasoning:m1:7" />)

    expect(screen.getByTestId('measured').textContent).toBe('2')
  })

  it('records the real finish time even if the UI clock was paused', () => {
    const probe = render(<DurationProbe active timerKey="reasoning:background" />)
    vi.mocked(document.hasFocus).mockReturnValue(false)
    window.dispatchEvent(new Event('blur'))

    act(() => {
      vi.advanceTimersByTime(5_000)
    })
    probe.rerender(<DurationProbe active={false} timerKey="reasoning:background" />)

    expect(screen.getByTestId('measured').textContent).toBe('5')
  })
})

describe('formatElapsed', () => {
  const HOUR = 3600

  // A reading is `Ns`, `M:SS` or `H:MM:SS`. Whatever the length of the turn, no reading may be read as a
  // longer or shorter time than it is: the minutes and seconds fields stop at 59, and a leading minutes
  // field that reaches 60 is an hour that was not named (`88:33` read as 88 hours).
  it('never writes minutes or seconds past 59, whatever the length of the turn', () => {
    for (let seconds = 0; seconds <= 40 * HOUR; seconds += 7) {
      const fields = formatElapsed(seconds).replace(/s$/, '').split(':').map(Number)
      const trailing = fields.slice(1)

      expect(Math.max(...trailing, 0), `${seconds}s -> ${formatElapsed(seconds)}`).toBeLessThanOrEqual(59)

      if (fields.length === 2) {
        expect(fields[0], `${seconds}s -> ${formatElapsed(seconds)}`).toBeLessThanOrEqual(59)
      }
    }
  })

  it('names the hours from the first hour on, and only then', () => {
    expect(formatElapsed(HOUR - 1).split(':')).toHaveLength(2)
    expect(formatElapsed(HOUR).split(':')).toHaveLength(3)
    expect(formatElapsed(59)).toBe('59s')
    expect(formatElapsed(60).split(':')).toHaveLength(2)
  })

  it('reads back as the time it measured', () => {
    const read = (text: string) =>
      text
        .replace(/s$/, '')
        .split(':')
        .map(Number)
        .reduce((total, field) => total * 60 + field, 0)

    for (let seconds = 0; seconds <= 40 * HOUR; seconds += 13) {
      expect(read(formatElapsed(seconds)), `${seconds}s`).toBe(seconds)
    }
  })

  it('shows an 88 minute turn as hours, minutes and seconds in the live timer', () => {
    const { container } = render(<ActivityTimerText seconds={88 * 60 + 33} />)

    // The timer draws one cell per character, so read the element's text, not a text node.
    expect(container.querySelector('[data-slot="activity-timer"]')?.textContent).toBe('1:28:33')
  })
})
