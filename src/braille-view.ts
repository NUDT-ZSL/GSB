import { maskToBraille } from "./braille-codec";

interface DotPlacement {
  dot: number;
  col: number;
  row: number;
}

const DOT_PLACEMENT: readonly DotPlacement[] = [
  { dot: 1, col: 1, row: 1 },
  { dot: 4, col: 2, row: 1 },
  { dot: 2, col: 1, row: 2 },
  { dot: 5, col: 2, row: 2 },
  { dot: 3, col: 1, row: 3 },
  { dot: 6, col: 2, row: 3 },
];

export function escapeHtml(value: string): string {
  return value
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}

export function renderCellHtml(mask: number, cellIndex: number, rowId: string): string {
  const dots = DOT_PLACEMENT.map((placement, bit) => {
    const on = (mask & (1 << bit)) !== 0;
    return `<span class="dot${on ? " is-on" : ""}" data-dot="${placement.dot}" data-bit="${bit}" data-cell="${cellIndex}" data-row="${escapeHtml(rowId)}" style="grid-column:${placement.col};grid-row:${placement.row}"></span>`;
  }).join("");
  return `<span class="dot-cell" data-cell-index="${cellIndex}" data-mask="${mask}" aria-hidden="true">${dots}</span>`;
}

export function renderMatrixHtml(masks: readonly number[], rowId: string): string {
  return `<span class="dot-matrix" role="img" aria-label="六点盲文点阵">${masks
    .map((mask, index) => renderCellHtml(mask, index, rowId))
    .join("")}</span>`;
}

export interface MatrixVerification {
  ok: boolean;
  verifiedDots: number;
  totalDots: number;
  mismatches: string[];
}

export function verifyMatrix(root: ParentNode, expectedMasks: readonly number[]): MatrixVerification {
  const mismatches: string[] = [];
  let verifiedDots = 0;
  let totalDots = 0;
  expectedMasks.forEach((expectedMask, cellIndex) => {
    const cell = root.querySelector<HTMLElement>(`.dot-cell[data-cell-index="${cellIndex}"]`);
    if (!cell) {
      mismatches.push(`missing-cell:${cellIndex}`);
      return;
    }
    DOT_PLACEMENT.forEach((placement, bit) => {
      totalDots += 1;
      const dot = cell.querySelector<HTMLElement>(`.dot[data-dot="${placement.dot}"]`);
      if (!dot) {
        mismatches.push(`missing-dot:c${cellIndex}:d${placement.dot}`);
        return;
      }
      const expectedOn = (expectedMask & (1 << bit)) !== 0;
      const actualOn = dot.classList.contains("is-on");
      const style = getComputedStyle(dot);
      const rect = dot.getBoundingClientRect();
      const rendered = rect.width >= 2 && rect.height >= 2 && style.display !== "none" && style.visibility !== "hidden";
      if (expectedOn !== actualOn) {
        mismatches.push(`class:c${cellIndex}:d${placement.dot}:expected-${expectedOn ? "on" : "off"}`);
      } else if (!rendered) {
        mismatches.push(`not-rendered:c${cellIndex}:d${placement.dot}`);
      } else {
        verifiedDots += 1;
      }
    });
  });
  return { ok: mismatches.length === 0 && verifiedDots === totalDots, verifiedDots, totalDots, mismatches };
}

export interface DotMatrixView {
  element: HTMLElement;
  setMasks: (masks: readonly number[]) => void;
  getSignature: () => string;
}

export function mountDotMatrix(host: HTMLElement, cellCount: number, rowId: string): DotMatrixView {
  host.classList.add("dot-matrix-host");
  host.innerHTML = `<span class="dot-matrix" role="img" aria-label="实时六点盲文点阵预览">${Array.from({ length: cellCount }, (_, cellIndex) => renderCellHtml(0, cellIndex, rowId)).join("")}</span>`;
  const matrix = host.querySelector<HTMLElement>(".dot-matrix")!;
  const cells = Array.from(matrix.querySelectorAll<HTMLElement>(".dot-cell"));
  let currentMasks = Array.from({ length: cellCount }, () => 0);

  const setMasks = (masks: readonly number[]): void => {
    currentMasks = Array.from({ length: cellCount }, (_, index) => masks[index] ?? 0);
    cells.forEach((cell, cellIndex) => {
      const mask = currentMasks[cellIndex];
      cell.dataset.mask = String(mask);
      cell.querySelectorAll<HTMLElement>(".dot").forEach((dot, bit) => {
        dot.classList.toggle("is-on", (mask & (1 << bit)) !== 0);
      });
    });
  };

  return {
    element: matrix,
    setMasks,
    getSignature: () => currentMasks.map((mask) => maskToBraille(mask)).join(""),
  };
}
