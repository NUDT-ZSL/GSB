import type { ReadyRecord, ResidencySnapshot } from '../types';
import type { MediaStageController } from './media-stage-controller';

export const EXPECTED_BLOCK_IDS = [
  'session-meta',
  'clip-player',
  'canvas-status',
  'media-caption',
  'animation-info',
  'chart',
  'media-library',
] as const;

class AuditBridge {
  readonly profile: 'standard' | 'scale' = __GSB_PROFILE__;
  readonly buildId = __GSB_BUILD_ID__;
  round = Number(new URLSearchParams(window.location.search).get('round') ?? '0') || 0;
  switchStartedAt = 0;
  ready: ReadyRecord | null = null;
  disposedRound = 0;
  network = { profileId: '', bandwidthMbps: 0, rttMs: 0, viewportId: '' };
  private readonly listeners = new Set<string>();
  private readonly controllers = new Set<MediaStageController>();

  setRound(round: number): void {
    this.round = round;
    this.ready = null;
  }

  setNetwork(network: Partial<AuditBridge['network']>): void {
    this.network = { ...this.network, ...network };
  }

  beginSwitch(): void {
    this.switchStartedAt = performance.now();
    this.ready = null;
  }

  markDisposed(round: number): void {
    this.disposedRound = round;
  }

  registerController(controller: MediaStageController): void {
    this.controllers.add(controller);
  }

  unregisterController(controller: MediaStageController): void {
    this.controllers.delete(controller);
  }

  trackListener(key: string): void {
    this.listeners.add(key);
  }

  untrackListener(key: string): void {
    this.listeners.delete(key);
  }

  reportReady(record: ReadyRecord): void {
    this.ready = record;
    document.documentElement.dataset.gsbReadyRound = String(record.round);
  }

  snapshotResidency(): ResidencySnapshot {
    let animationTicks = 0;
    let activeFrames = 0;
    let retainedImages = 0;
    for (const controller of this.controllers) {
      animationTicks += controller.tickCount;
      if (controller.isActive) {
        activeFrames += 1;
        retainedImages += controller.retainedImageCount;
      }
    }
    return {
      domElements: document.querySelectorAll('*').length,
      mediaNodes: document.querySelectorAll('img, video, canvas, audio').length,
      trackedListeners: this.listeners.size,
      activeControllers: this.controllers.size,
      timers: 0,
      animationFrames: activeFrames,
      observers: 0,
      objectUrls: 0,
      trackedObjects: this.controllers.size + retainedImages + this.listeners.size,
      animationTicks,
    };
  }
}

export const auditBridge = new AuditBridge();

declare global {
  interface Window {
    __GSB_BRIDGE__?: AuditBridge;
  }
}

window.__GSB_BRIDGE__ = auditBridge;
