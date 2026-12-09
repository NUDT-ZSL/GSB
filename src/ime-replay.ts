import type {
  GeometrySnapshot,
  ImeReplayResult,
  ImeSessionObservation,
  ImeUpdateSample,
} from "./types";
import type { ImeController, PreparedImeSession } from "./ime-controller";
import type { ObservationBuffer } from "./observation";
import { waitMs } from "./observation";

interface ImeSessionRecord extends PreparedImeSession {
  pinyin: string;
  strokeIntervalMs: number;
  candidateDwellMs: number;
  gapBeforeMs: number;
}

interface ImeSequenceFile {
  sequenceId: string;
  sessions: ImeSessionRecord[];
}

function isSequenceFile(value: unknown): value is ImeSequenceFile {
  if (typeof value !== "object" || value === null) return false;
  const candidate = value as Partial<ImeSequenceFile>;
  return typeof candidate.sequenceId === "string" && Array.isArray(candidate.sessions);
}

function dispatchComposition(input: HTMLInputElement, type: string, data: string): void {
  input.dispatchEvent(new CompositionEvent(type, { bubbles: true, cancelable: true, data }));
}

function commitNativeInputValue(input: HTMLInputElement, value: string): void {
  const descriptor = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value");
  descriptor?.set?.call(input, value);
  input.dispatchEvent(new InputEvent("input", { bubbles: true, cancelable: true, inputType: "insertText", data: value }));
}

function nextFrameLatency(start: number): Promise<number> {
  return new Promise((resolve) => {
    requestAnimationFrame(() => {
      requestAnimationFrame(() => {
        resolve(Number((performance.now() - start).toFixed(3)));
      });
    });
  });
}

function maxGeometryShift(before: GeometrySnapshot, after: GeometrySnapshot): number {
  return Math.max(
    Math.abs(after.previewTop - before.previewTop),
    Math.abs(after.legendTop - before.legendTop),
    Math.abs(after.hintTop - before.hintTop),
  );
}

export async function runImeSequence(
  controller: ImeController,
  observation: ObservationBuffer,
  snapshotGeometry: () => GeometrySnapshot,
  sequenceUnknown: unknown,
): Promise<ImeReplayResult> {
  if (!isSequenceFile(sequenceUnknown)) throw new Error("invalid IME sequence record");
  const sequence = sequenceUnknown;
  const interactionStart = performance.now();
  const sessions: ImeSessionObservation[] = [];
  const updateSamples: ImeUpdateSample[] = [];

  for (let sessionIndex = 0; sessionIndex < sequence.sessions.length; sessionIndex += 1) {
    const session = sequence.sessions[sessionIndex];
    await waitMs(session.gapBeforeMs);
    controller.resetBaseline();
    controller.prepare(session);
    controller.input.focus({ preventScroll: true });

    const geometryBefore = snapshotGeometry();
    const clsWindowStart = performance.now();
    dispatchComposition(controller.input, "compositionstart", "");

    let prefix = "";
    let maxUpdateMs = 0;
    const letters = Array.from(session.pinyin);
    for (let strokeIndex = 0; strokeIndex < letters.length; strokeIndex += 1) {
      prefix += letters[strokeIndex];
      await waitMs(session.strokeIntervalMs);
      const updateStart = performance.now();
      dispatchComposition(controller.input, "compositionupdate", prefix);
      const eventToFrameMs = await nextFrameLatency(updateStart);
      maxUpdateMs = Math.max(maxUpdateMs, eventToFrameMs);
      updateSamples.push({
        seq: sessionIndex + 1,
        phase: "composition-update",
        dataLength: prefix.length,
        eventToFrameMs,
        handlerMs: controller.lastHandlerMs,
      });
    }

    controller.showCandidates(session.candidates, session.chosenIndex);
    await waitMs(session.candidateDwellMs);

    const terminalStart = performance.now();
    let terminalScreenAt = 0;
    if (session.kind === "commit") {
      const chosen = session.candidates[session.chosenIndex] ?? session.candidates[0] ?? "";
      commitNativeInputValue(controller.input, chosen);
      dispatchComposition(controller.input, "compositionend", chosen);
    } else {
      controller.cancel();
      dispatchComposition(controller.input, "compositionend", "");
    }
    const responseMs = await nextFrameLatency(terminalStart);
    terminalScreenAt = performance.now();
    await waitMs(24);

    const geometryAfter = snapshotGeometry();
    const clsRecords = observation.getClsSince(clsWindowStart);
    const clsDelta = Number(clsRecords.reduce((sum, record) => sum + record.value, 0).toFixed(6));
    const rowJumpPx = Number(
      (Math.abs(geometryAfter.activeRowTop - geometryBefore.activeRowTop)
        + Math.abs(geometryAfter.listScrollTop - geometryBefore.listScrollTop)).toFixed(3),
    );
    const regionShiftPx = Number(maxGeometryShift(geometryBefore, geometryAfter).toFixed(3));

    sessions.push({
      seq: sessionIndex + 1,
      sessionId: session.id,
      kind: session.kind,
      annotationId: session.annotationId,
      dispatchAt: Number((terminalStart - interactionStart).toFixed(3)),
      terminalScreenAt: Number((terminalScreenAt - interactionStart).toFixed(3)),
      responseMs,
      handlerMs: controller.lastHandlerMs,
      updateCount: letters.length,
      maxUpdateMs: Number(maxUpdateMs.toFixed(3)),
      clsDelta,
      rowJumpPx,
      regionShiftPx,
      geometryBefore,
      geometryAfter,
      previewSignature: controller.preview.getSignature(),
      restored: session.kind === "cancel"
        ? controller.preview.getSignature() === controller.baselineCells.map((mask) => String.fromCodePoint(0x2800 + mask)).join("")
        : true,
    });
  }

  await waitMs(260);
  const interactionEnd = performance.now();
  const clsRecords = observation.getClsSince(interactionStart);
  const clsTotal = Number(clsRecords.reduce((sum, record) => sum + record.value, 0).toFixed(6));
  const clsWithoutRecentInput = Number(
    clsRecords.filter((record) => !record.hadRecentInput).reduce((sum, record) => sum + record.value, 0).toFixed(6),
  );
  const rowJumpCount = sessions.filter((session) => session.rowJumpPx > 1).length;
  const maxRowJumpPx = Number(Math.max(0, ...sessions.map((session) => session.rowJumpPx)).toFixed(3));
  const maxRegionShiftPx = Number(Math.max(0, ...sessions.map((session) => session.regionShiftPx)).toFixed(3));

  return {
    sequenceId: sequence.sequenceId,
    interactionStart: Number(interactionStart.toFixed(3)),
    interactionEnd: Number(interactionEnd.toFixed(3)),
    totalSessions: sessions.length,
    commitSessions: sessions.filter((session) => session.kind === "commit").length,
    cancelSessions: sessions.filter((session) => session.kind === "cancel").length,
    sessions,
    updateSamples: updateSamples.slice(-2000),
    clsTotal,
    clsWithoutRecentInput,
    rowJumpCount,
    maxRowJumpPx,
    maxRegionShiftPx,
  };
}
