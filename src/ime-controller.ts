import { encodeBrailleText, masksToBraille } from "./braille-codec";
import { escapeHtml, type DotMatrixView } from "./braille-view";

export interface PreparedImeSession {
  id: string;
  kind: "commit" | "cancel";
  annotationId: string;
  expectedCells: number[];
  candidates: string[];
  chosenIndex: number;
}

export class ImeController {
  readonly input: HTMLInputElement;
  readonly preview: DotMatrixView;
  readonly readout: HTMLElement;
  readonly candidateStrip: HTMLElement;
  readonly status: HTMLElement;
  readonly baselineCells: number[];
  readonly baselineText: string;

  private pending: PreparedImeSession | null = null;
  lastHandlerMs = 0;
  lastUpdateAt = 0;

  constructor(
    input: HTMLInputElement,
    preview: DotMatrixView,
    readout: HTMLElement,
    candidateStrip: HTMLElement,
    status: HTMLElement,
    baselineCells: readonly number[],
    baselineText: string,
  ) {
    this.input = input;
    this.preview = preview;
    this.readout = readout;
    this.candidateStrip = candidateStrip;
    this.status = status;
    this.baselineCells = [...baselineCells];
    this.baselineText = baselineText;

    input.addEventListener("compositionstart", this.handleCompositionStart);
    input.addEventListener("compositionupdate", this.handleCompositionUpdate);
    input.addEventListener("compositionend", this.handleCompositionEnd);
  }

  prepare(session: PreparedImeSession): void {
    this.pending = session;
    this.candidateStrip.dataset.state = "idle";
    this.candidateStrip.innerHTML = "";
  }

  resetBaseline(): void {
    this.input.value = this.baselineText;
    this.preview.setMasks(this.baselineCells);
    this.readout.textContent = masksToBraille(this.baselineCells);
    this.candidateStrip.dataset.state = "idle";
    this.candidateStrip.innerHTML = "";
    this.status.textContent = "就绪：固定当前点校行，等待组合输入";
  }

  showCandidates(candidates: readonly string[], chosenIndex: number): void {
    this.candidateStrip.dataset.state = "candidates";
    this.candidateStrip.innerHTML = candidates
      .map((candidate, index) => {
        const selected = index === chosenIndex ? " is-selected" : "";
        return `<span class="candidate-chip${selected}" data-candidate-index="${index}">${escapeHtml(candidate)}</span>`;
      })
      .join("");
  }

  commit(text: string): void {
    const cells = this.pending?.expectedCells.length ? this.pending.expectedCells : encodeBrailleText(text);
    this.preview.setMasks(cells);
    this.readout.textContent = masksToBraille(cells);
    this.status.textContent = `候选已上屏：${text}`;
    this.candidateStrip.dataset.state = "committed";
    this.candidateStrip.innerHTML = `<span class="candidate-committed">上屏 ${escapeHtml(text)}</span>`;
  }

  cancel(): void {
    this.input.value = this.baselineText;
    this.preview.setMasks(this.baselineCells);
    this.readout.textContent = masksToBraille(this.baselineCells);
    this.status.textContent = "组合已取消：预览与图例恢复基线";
    this.candidateStrip.dataset.state = "cancelled";
    this.candidateStrip.innerHTML = `<span class="candidate-cancelled">已取消组合</span>`;
  }

  private readonly handleCompositionStart = (): void => {
    this.status.textContent = "组合开始：逐格更新点阵预览";
  };

  private readonly handleCompositionUpdate = (event: CompositionEvent): void => {
    const startedAt = performance.now();
    const data = event.data ?? "";
    const masks = encodeBrailleText(data);
    this.preview.setMasks(masks);
    this.readout.textContent = masks.length > 0 ? masksToBraille(masks) : data;
    this.lastHandlerMs = Number((performance.now() - startedAt).toFixed(3));
    this.lastUpdateAt = performance.now();
    this.status.textContent = `组合更新：${data || "（空）"}`;
  };

  private readonly handleCompositionEnd = (event: CompositionEvent): void => {
    const data = event.data ?? "";
    if (data.trim().length > 0) this.commit(data);
    else this.cancel();
  };
}
