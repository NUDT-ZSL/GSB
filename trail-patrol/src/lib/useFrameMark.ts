import { useLayoutEffect } from 'react';
import { frameLatency } from './metrics';

export function useFrameMark(): void {
  useLayoutEffect(() => {
    const frame = requestAnimationFrame((timestamp) => frameLatency.noteFrame(timestamp));
    return () => cancelAnimationFrame(frame);
  });
}
