export const BRAILLE_LETTER_MASKS: Readonly<Record<string, number>> = {
  a: 0b000001,
  b: 0b000011,
  c: 0b001001,
  d: 0b011001,
  e: 0b010001,
  f: 0b001011,
  g: 0b011011,
  h: 0b010011,
  i: 0b001010,
  j: 0b011010,
  k: 0b000101,
  l: 0b000111,
  m: 0b001101,
  n: 0b011101,
  o: 0b010101,
  p: 0b001111,
  q: 0b011111,
  r: 0b010111,
  s: 0b001110,
  t: 0b011110,
  u: 0b100101,
  v: 0b100111,
  w: 0b111010,
  x: 0b101101,
  y: 0b111101,
  z: 0b110101,
};

export function maskToBraille(mask: number): string {
  return String.fromCodePoint(0x2800 + (mask & 0x3f));
}

export function masksToBraille(masks: readonly number[]): string {
  return masks.map(maskToBraille).join("");
}

export function encodeBrailleText(text: string): number[] {
  const masks: number[] = [];
  for (const char of text.toLowerCase()) {
    const mask = BRAILLE_LETTER_MASKS[char];
    if (mask !== undefined) masks.push(mask);
  }
  return masks;
}

export function waitForNextFrames(count = 2): Promise<void> {
  return new Promise((resolve) => {
    let remaining = count;
    const frame = (): void => {
      remaining -= 1;
      if (remaining <= 0) resolve();
      else requestAnimationFrame(frame);
    };
    requestAnimationFrame(frame);
  });
}

export function nextFrameTimestamp(): Promise<number> {
  return new Promise((resolve) => {
    requestAnimationFrame((timestamp) => resolve(timestamp));
  });
}
