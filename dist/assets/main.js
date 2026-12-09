"use strict";
const round = (value, digits = 3) => Number(value.toFixed(digits));
async function fetchJson(url) {
    const response = await fetch(url, { cache: "no-store" });
    if (!response.ok)
        throw new Error(`Failed to fetch ${url}: ${response.status}`);
    return (await response.json());
}
function waitFrames(count = 2) {
    return new Promise((resolve) => {
        let remaining = count;
        const tick = () => {
            remaining -= 1;
            if (remaining <= 0)
                resolve();
            else
                requestAnimationFrame(tick);
        };
        requestAnimationFrame(tick);
    });
}
class PosterLab {
    ready = false;
    canvas = document.getElementById("poster-canvas");
    ctx = this.canvas.getContext("2d", { alpha: false });
    stage = document.getElementById("canvas-stage");
    toolbar = document.querySelector(".toolbar");
    statusReady = document.getElementById("status-ready");
    statusScale = document.getElementById("status-scale");
    statusZoom = document.getElementById("status-zoom");
    statusDpr = document.getElementById("status-dpr");
    statusBuffer = document.getElementById("status-buffer");
    statusVisible = document.getElementById("status-visible");
    statusSelected = document.getElementById("status-selected");
    statusFrame = document.getElementById("status-frame");
    ledgerPanel = document.getElementById("ledger-panel");
    ledgerLatest = document.getElementById("ledger-latest");
    ledgerList = document.getElementById("ledger-list");
    modeBadge = document.getElementById("mode-badge");
    fingerprintCanvas = document.createElement("canvas");
    policy;
    doc;
    buildId = "unknown";
    scenario = "manual";
    mode = "edit";
    order = [];
    camera = { zoom: 1, panX: 0, panY: 0 };
    cssWidth = 1;
    cssHeight = 1;
    dpr = 1;
    backingScale = 1;
    backingKey = "";
    visibleCount = 0;
    selectedId = null;
    drag = null;
    renderScheduled = false;
    pendingTrigger = "frame";
    lastPhases = { textMs: 0, svgMs: 0, compositeMs: 0, totalMs: 0 };
    readyInfo = null;
    initError = null;
    initialized = false;
    pendingInputs = [];
    drawRecords = [];
    bufferAccounts = [];
    drawSeq = 0;
    bufferSeq = 0;
    layerCaches = new Map();
    svgImages = new Map();
    resizeObserver = new ResizeObserver(() => this.syncViewport("stage-resize"));
    constructor() {
        this.canvas.addEventListener("pointerdown", this.onPointerDown, { passive: false });
        this.canvas.addEventListener("pointermove", this.onPointerMove, { passive: false });
        this.canvas.addEventListener("pointerup", this.onPointerUp, { passive: false });
        this.canvas.addEventListener("pointercancel", this.onPointerUp, { passive: false });
        this.canvas.addEventListener("wheel", this.onWheel, { passive: false });
        this.toolbar.addEventListener("click", this.onToolbarClick);
        window.addEventListener("resize", this.onWindowResize);
        this.resizeObserver.observe(this.stage);
        const toggle = document.getElementById("toggle-ledger");
        toggle?.addEventListener("click", () => {
            const hidden = !this.ledgerPanel.hidden;
            this.ledgerPanel.hidden = hidden;
            toggle.setAttribute("aria-expanded", String(!hidden));
        });
    }
    async start() {
        try {
            const params = new URLSearchParams(window.location.search);
            this.scenario = params.get("scenario") ?? "manual";
            this.buildId = document.documentElement.dataset.buildId || "unknown";
            this.policy = await fetchJson("./policy/evaluation-policy.json");
            const shareId = params.get("share");
            if (shareId) {
                this.mode = "share";
                this.doc = await fetchJson(`./share/${encodeURIComponent(shareId)}.json`);
                this.doc.mode = "share";
                this.modeBadge.textContent = "共享会话";
                this.modeBadge.classList.add("share");
            }
            else {
                const scale = params.get("scale") === "triple" ? "triple" : "base";
                const bundle = await fetchJson("./data/poster-corpus.json");
                this.doc = bundle.tiers[scale];
                this.doc.mode = "edit";
            }
            this.order = this.sortOrder();
            this.measureStage();
            if (this.mode === "share" && this.doc.camera) {
                this.camera = { ...this.doc.camera };
            }
            else {
                this.camera = this.fitCamera();
            }
            this.configureBacking("initial-load", "navigation");
            await this.prepareFonts();
            await this.preloadSvgImages();
            this.renderFrame(performance.now(), "initial-load");
            await waitFrames(2);
            const clarity = this.assessOverallClarity();
            const visibleShare = this.doc.fragments.length > 0 ? this.visibleCount / this.doc.fragments.length : 0;
            this.readyInfo = {
                ready: true,
                at: performance.now(),
                buildId: this.buildId,
                mode: this.mode,
                scenario: this.scenario,
                firstScreen: {
                    totalFragments: this.doc.fragments.length,
                    visibleFragments: this.visibleCount,
                    visibleShare: round(visibleShare, 4),
                    readyMsSinceNavigation: round(performance.now(), 2)
                },
                clarity
            };
            this.ready = true;
            this.statusReady.textContent = `首屏可辨 ${this.readyInfo.firstScreen.readyMsSinceNavigation.toFixed(0)} ms`;
            this.statusReady.classList.add("ok");
            this.statusScale.textContent = `语料 ${this.doc.tier ?? this.scenario} ${this.doc.fragments.length}`;
            this.updateStatus();
            this.updateLedgerPanel();
            this.initialized = true;
        }
        catch (error) {
            this.initError = error instanceof Error ? error.message : String(error);
            this.statusReady.textContent = `初始化失败：${this.initError}`;
            this.statusReady.classList.add("warn");
            console.error("[poster-lab] initialization failed", error);
        }
    }
    getReady() {
        return this.readyInfo;
    }
    async waitForSettled() {
        await waitFrames(2);
        return { phases: { ...this.lastPhases }, records: this.drawRecords.length };
    }
    findTarget(role, ordinal) {
        const target = this.doc.fragments.find((fragment) => fragment.usageTarget?.role === role && fragment.usageTarget.ordinal === ordinal);
        return target?.id ?? null;
    }
    getFragmentScreenRect(id) {
        const fragment = this.getFragment(id);
        if (!fragment)
            return null;
        return this.toScreenRect(fragment);
    }
    getCurrentCamera() {
        return { ...this.camera, dpr: this.dpr, backingScale: this.backingScale, cssWidth: this.cssWidth, cssHeight: this.cssHeight };
    }
    drainDrawRecords() {
        return this.drawRecords.splice(0, this.drawRecords.length);
    }
    getBufferAccounts() {
        return this.bufferAccounts.map((account) => ({ ...account }));
    }
    drainBufferAccounts() {
        return this.bufferAccounts.splice(0, this.bufferAccounts.length);
    }
    getMemoryTelemetry() {
        const memory = performance.memory;
        return {
            jsHeap: memory ? { ...memory } : null,
            layerCacheCount: this.layerCaches.size,
            drawRecordBuffer: this.drawRecords.length,
            bufferAccountCount: this.bufferAccounts.length
        };
    }
    syncViewport(reason = "external-sync") {
        if (!this.policy || !this.initialized)
            return;
        this.measureStage();
        this.configureBacking(reason, reason);
        this.updateStatus();
        this.requestRender(reason);
    }
    getComparisonSnapshot() {
        this.renderFrame(performance.now(), "comparison-snapshot");
        const claritySummary = this.assessOverallClarity();
        const fragments = this.order.map((id) => {
            const fragment = this.getFragment(id);
            const screen = this.toScreenRect(fragment);
            const clarity = this.assessFragmentClarity(fragment);
            return {
                id: fragment.id,
                type: fragment.type,
                role: fragment.role,
                usageTarget: fragment.usageTarget ? { ...fragment.usageTarget } : null,
                orderIndex: this.order.indexOf(id),
                z: fragment.z,
                x: round(fragment.x, 3),
                y: round(fragment.y, 3),
                w: round(fragment.w, 3),
                h: round(fragment.h, 3),
                screen,
                style: {
                    fontSize: fragment.text?.fontSize,
                    fontFamily: fragment.text?.fontFamily,
                    strokeWidth: fragment.svg?.strokeWidth,
                    lineWidthCss: fragment.svg ? round((fragment.svg.strokeWidth * Math.min(fragment.w, fragment.h)) / 100, 3) : undefined
                },
                clarity,
                pixelHash: this.hashLayer(fragment)
            };
        });
        return {
            buildId: this.buildId,
            mode: this.mode,
            url: window.location.href,
            scenario: this.scenario,
            readyAt: this.readyInfo?.at ?? null,
            viewport: {
                cssWidth: round(this.cssWidth, 2),
                cssHeight: round(this.cssHeight, 2),
                innerWidth: window.innerWidth,
                innerHeight: window.innerHeight,
                dpr: this.dpr
            },
            camera: { ...this.camera },
            backing: { width: this.canvas.width, height: this.canvas.height, pixels: this.canvas.width * this.canvas.height, scale: round(this.backingScale, 5) },
            layerOrder: [...this.order],
            fragments,
            claritySummary
        };
    }
    exportShareDocument() {
        return {
            schema: "poster-share-document/v1",
            tier: this.doc.tier,
            buildId: this.buildId,
            poster: { ...this.doc.poster },
            fragments: this.doc.fragments.map((fragment) => ({ ...fragment, text: fragment.text ? { ...fragment.text } : undefined, svg: fragment.svg ? { ...fragment.svg } : undefined, usageTarget: fragment.usageTarget ? { ...fragment.usageTarget } : undefined })),
            layerOrder: [...this.order],
            sequenceId: this.doc.sequenceId,
            camera: { ...this.camera },
            mode: "share"
        };
    }
    getFragment(id) {
        return this.doc.fragments.find((fragment) => fragment.id === id);
    }
    sortedFragments() {
        return [...this.doc.fragments].sort((a, b) => a.z - b.z || a.id.localeCompare(b.id));
    }
    sortOrder() {
        return this.sortedFragments().map((fragment) => fragment.id);
    }
    measureStage() {
        this.cssWidth = Math.max(1, this.stage.clientWidth);
        this.cssHeight = Math.max(1, this.stage.clientHeight);
    }
    fitCamera() {
        const scale = Math.min(this.cssWidth / this.doc.poster.width, this.cssHeight / this.doc.poster.height);
        return {
            zoom: round(scale, 6),
            panX: round((this.cssWidth - this.doc.poster.width * scale) / 2, 3),
            panY: round((this.cssHeight - this.doc.poster.height * scale) / 2, 3)
        };
    }
    clampZoom(zoom) {
        return Math.min(2.25, Math.max(0.5, zoom));
    }
    configureBacking(reason, trigger) {
        if (!this.policy)
            return;
        this.measureStage();
        const dpr = Math.max(1, Number(window.devicePixelRatio) || 1);
        const table = this.policy.render.backingScaleByDpr;
        const budgetFactor = this.policy.thresholds.bufferPixelsToCssViewportMax;
        let scale = Number(table[String(dpr)] ?? Math.min(dpr, Math.sqrt(budgetFactor)));
        scale = Math.min(scale, Math.sqrt(budgetFactor) - 0.000001);
        let width = Math.max(1, Math.round(this.cssWidth * scale));
        let height = Math.max(1, Math.round(this.cssHeight * scale));
        const maxStagePixels = Math.floor(budgetFactor * this.cssWidth * this.cssHeight);
        if (width * height > maxStagePixels) {
            const shrink = Math.sqrt(maxStagePixels / (width * height));
            width = Math.max(1, Math.floor(width * shrink));
            height = Math.max(1, Math.floor(height * shrink));
        }
        const key = `${width}x${height}@${dpr}`;
        this.dpr = dpr;
        this.backingScale = width / this.cssWidth;
        if (this.backingKey === key)
            return;
        this.backingKey = key;
        this.canvas.width = width;
        this.canvas.height = height;
        this.recordBufferAccount(reason, trigger);
    }
    recordBufferAccount(reason, trigger) {
        if (!this.policy)
            return;
        const width = this.canvas.width;
        const height = this.canvas.height;
        const pixels = width * height;
        const viewportCssPixels = window.innerWidth * window.innerHeight;
        const stageCssPixels = this.cssWidth * this.cssHeight;
        const maxAllowedPixels = Math.floor(this.policy.thresholds.bufferPixelsToCssViewportMax * viewportCssPixels);
        const layerCachePixels = [...this.layerCaches.values()].reduce((sum, cache) => sum + cache.canvas.width * cache.canvas.height, 0);
        const account = {
            seq: (this.bufferSeq += 1),
            at: round(performance.now(), 2),
            scenario: this.scenario,
            reason,
            trigger,
            width,
            height,
            pixels,
            cssWidth: Math.round(this.cssWidth),
            cssHeight: Math.round(this.cssHeight),
            dpr: this.dpr,
            backingScale: round(this.backingScale, 5),
            viewportCssPixels,
            stageCssPixels: Math.round(stageCssPixels),
            bufferToViewportCssRatio: round(pixels / viewportCssPixels, 6),
            bufferToStageCssRatio: round(pixels / stageCssPixels, 6),
            maxAllowedPixels,
            withinBudget: pixels <= maxAllowedPixels && pixels <= Math.floor(this.policy.thresholds.bufferPixelsToCssViewportMax * stageCssPixels),
            zoom: round(this.camera.zoom, 4),
            visibleFragmentCount: this.countVisibleFragments(),
            layerCachePixels
        };
        this.bufferAccounts.push(account);
        const cap = this.policy.thresholds.recordCaps.bufferAccounts;
        if (this.bufferAccounts.length > cap)
            this.bufferAccounts.splice(0, this.bufferAccounts.length - cap);
        this.updateLedgerPanel();
    }
    async prepareFonts() {
        try {
            await Promise.all([
                document.fonts.load('16px "Noto Sans SC"'),
                document.fonts.load('40px "Noto Serif SC"'),
                document.fonts.ready
            ]);
        }
        catch (error) {
            console.warn("[poster-lab] font preparation warning", error);
        }
    }
    async preloadSvgImages() {
        await Promise.all(this.doc.fragments
            .filter((fragment) => fragment.type === "svg" && Boolean(fragment.svg))
            .map((fragment) => new Promise((resolve) => {
            const image = new Image();
            image.decoding = "async";
            image.onload = () => {
                this.svgImages.set(fragment.id, image);
                resolve();
            };
            image.onerror = () => {
                this.svgImages.set(fragment.id, image);
                resolve();
            };
            image.src = `data:image/svg+xml;charset=utf-8,${encodeURIComponent(fragment.svg.markup)}`;
        })));
    }
    enqueueInput(input) {
        this.pendingInputs.push({ inputAt: input.inputAt ?? performance.now(), trigger: input.trigger, action: input.action, fragmentId: input.fragmentId, fragmentType: input.fragmentType });
    }
    requestRender(trigger) {
        this.pendingTrigger = trigger;
        if (this.renderScheduled)
            return;
        this.renderScheduled = true;
        requestAnimationFrame((timestamp) => {
            this.renderScheduled = false;
            this.renderFrame(timestamp, this.pendingTrigger);
        });
    }
    onWindowResize = () => {
        this.syncViewport("window-resize");
    };
    onToolbarClick = (event) => {
        const button = event.target.closest("button");
        if (!button)
            return;
        if (button.dataset.zoom !== undefined) {
            const zoom = Number(button.dataset.zoom);
            this.enqueueInput({ inputAt: event.timeStamp, trigger: "zoom-button", action: "zoom" });
            this.setZoom(zoom, undefined, "toolbar-button");
            return;
        }
        if (button.id === "zoom-in") {
            this.enqueueInput({ inputAt: event.timeStamp, trigger: "zoom-button", action: "zoom-in" });
            this.setZoom(this.clampZoom(this.camera.zoom * 1.12), undefined, "toolbar-zoom-in");
            return;
        }
        if (button.id === "zoom-out") {
            this.enqueueInput({ inputAt: event.timeStamp, trigger: "zoom-button", action: "zoom-out" });
            this.setZoom(this.clampZoom(this.camera.zoom / 1.12), undefined, "toolbar-zoom-out");
            return;
        }
        const action = button.dataset.action;
        if (action) {
            this.enqueueInput({ inputAt: event.timeStamp, trigger: "layer-button", action });
            this.applyLayerAction(action);
        }
    };
    setZoom(nextZoom, focal, trigger = "zoom") {
        const zoom = this.clampZoom(nextZoom);
        const rect = this.canvas.getBoundingClientRect();
        const focalX = focal === undefined ? rect.width / 2 : focal.x - rect.left;
        const focalY = focal === undefined ? rect.height / 2 : focal.y - rect.top;
        const worldX = (focalX - this.camera.panX) / this.camera.zoom;
        const worldY = (focalY - this.camera.panY) / this.camera.zoom;
        this.camera.zoom = zoom;
        this.camera.panX = focalX - worldX * zoom;
        this.camera.panY = focalY - worldY * zoom;
        this.updateZoomButtons();
        this.recordBufferAccount("zoom", trigger);
        this.requestRender(trigger);
    }
    onWheel = (event) => {
        event.preventDefault();
        const factor = Math.exp(-event.deltaY * 0.0016);
        this.enqueueInput({ inputAt: event.timeStamp, trigger: "wheel", action: "wheel-zoom" });
        this.setZoom(this.clampZoom(this.camera.zoom * factor), { x: event.clientX, y: event.clientY }, "wheel");
    };
    hitTest(clientX, clientY) {
        const rect = this.canvas.getBoundingClientRect();
        const screenX = clientX - rect.left;
        const screenY = clientY - rect.top;
        const worldX = (screenX - this.camera.panX) / this.camera.zoom;
        const worldY = (screenY - this.camera.panY) / this.camera.zoom;
        for (let index = this.order.length - 1; index >= 0; index -= 1) {
            const fragment = this.getFragment(this.order[index]);
            if (!fragment)
                continue;
            if (worldX >= fragment.x && worldX <= fragment.x + fragment.w && worldY >= fragment.y && worldY <= fragment.y + fragment.h) {
                return fragment;
            }
        }
        return null;
    }
    onPointerDown = (event) => {
        if (event.button !== 0)
            return;
        event.preventDefault();
        const fragment = this.hitTest(event.clientX, event.clientY);
        if (!fragment) {
            this.selectedId = null;
            this.updateStatus();
            return;
        }
        this.selectedId = fragment.id;
        this.drag = { id: fragment.id, pointerId: event.pointerId, lastClientX: event.clientX, lastClientY: event.clientY };
        this.canvas.setPointerCapture(event.pointerId);
        this.canvas.classList.add("dragging");
        this.updateStatus();
        this.enqueueInput({ inputAt: event.timeStamp, trigger: "pointerdown", action: "drag-start", fragmentId: fragment.id, fragmentType: fragment.type });
        this.requestRender("drag-start");
    };
    onPointerMove = (event) => {
        if (!this.drag)
            return;
        event.preventDefault();
        const fragment = this.getFragment(this.drag.id);
        if (!fragment)
            return;
        const deltaX = event.clientX - this.drag.lastClientX;
        const deltaY = event.clientY - this.drag.lastClientY;
        this.drag.lastClientX = event.clientX;
        this.drag.lastClientY = event.clientY;
        fragment.x += deltaX / this.camera.zoom;
        fragment.y += deltaY / this.camera.zoom;
        this.enqueueInput({ inputAt: event.timeStamp, trigger: "pointermove", action: "drag-move", fragmentId: fragment.id, fragmentType: fragment.type });
        this.requestRender("drag-move");
    };
    onPointerUp = (event) => {
        if (!this.drag)
            return;
        event.preventDefault();
        const fragmentId = this.drag.id;
        try {
            this.canvas.releasePointerCapture(this.drag.pointerId);
        }
        catch {
            // Pointer capture may already be released by the browser.
        }
        this.drag = null;
        this.canvas.classList.remove("dragging");
        this.enqueueInput({ inputAt: event.timeStamp, trigger: "pointerup", action: "drag-end", fragmentId, fragmentType: this.getFragment(fragmentId)?.type });
        this.updateStatus();
        this.requestRender("drag-end");
    };
    applyLayerAction(action) {
        const fragment = this.getSelected();
        if (!fragment) {
            this.statusSelected.textContent = "请先在画布选择片段";
            return;
        }
        const sorted = this.sortedFragments();
        const index = sorted.findIndex((item) => item.id === fragment.id);
        if (action === "bring-to-front") {
            fragment.z = Math.max(...sorted.map((item) => item.z)) + 1;
        }
        else if (action === "send-to-back") {
            fragment.z = Math.min(...sorted.map((item) => item.z)) - 1;
        }
        else if (action === "move-forward" && index >= 0 && index < sorted.length - 1) {
            const next = sorted[index + 1];
            const currentZ = fragment.z;
            fragment.z = next.z;
            next.z = currentZ;
        }
        else if (action === "move-backward" && index > 0) {
            const previous = sorted[index - 1];
            const currentZ = fragment.z;
            fragment.z = previous.z;
            previous.z = currentZ;
        }
        this.order = this.sortOrder();
        this.updateStatus();
        this.requestRender(`layer-${action}`);
    }
    getSelected() {
        return this.selectedId ? this.getFragment(this.selectedId) ?? null : null;
    }
    countVisibleFragments() {
        let count = 0;
        for (const id of this.order) {
            const fragment = this.getFragment(id);
            if (fragment && this.isFragmentVisible(fragment))
                count += 1;
        }
        return count;
    }
    visibleWorldBounds() {
        return {
            left: -this.camera.panX / this.camera.zoom,
            top: -this.camera.panY / this.camera.zoom,
            right: this.cssWidth / this.camera.zoom - this.camera.panX / this.camera.zoom,
            bottom: this.cssHeight / this.camera.zoom - this.camera.panY / this.camera.zoom
        };
    }
    isFragmentVisible(fragment) {
        const bounds = this.visibleWorldBounds();
        return fragment.x <= bounds.right && fragment.x + fragment.w >= bounds.left && fragment.y <= bounds.bottom && fragment.y + fragment.h >= bounds.top;
    }
    toScreenRect(fragment) {
        const x = fragment.x * this.camera.zoom + this.camera.panX;
        const y = fragment.y * this.camera.zoom + this.camera.panY;
        const width = fragment.w * this.camera.zoom;
        const height = fragment.h * this.camera.zoom;
        const visible = this.isFragmentVisible(fragment);
        const fullyVisible = x >= 0 && y >= 0 && x + width <= this.cssWidth && y + height <= this.cssHeight;
        return { x: round(x, 2), y: round(y, 2), width: round(width, 2), height: round(height, 2), cx: round(x + width / 2, 2), cy: round(y + height / 2, 2), visible, fullyVisible };
    }
    renderFrame(now, trigger) {
        const frameStart = performance.now();
        const ctx = this.ctx;
        ctx.setTransform(1, 0, 0, 1, 0, 0);
        ctx.fillStyle = "#dfe5ef";
        ctx.fillRect(0, 0, this.canvas.width, this.canvas.height);
        ctx.setTransform(this.backingScale, 0, 0, this.backingScale, 0, 0);
        ctx.fillStyle = "#dfe5ef";
        ctx.fillRect(0, 0, this.cssWidth, this.cssHeight);
        ctx.translate(this.camera.panX, this.camera.panY);
        ctx.scale(this.camera.zoom, this.camera.zoom);
        const poster = this.doc.poster;
        ctx.save();
        ctx.shadowColor = "rgba(15, 23, 42, 0.22)";
        ctx.shadowBlur = 22;
        ctx.shadowOffsetY = 10;
        ctx.fillStyle = poster.background;
        this.roundRectPath(ctx, 0, 0, poster.width, poster.height, 18);
        ctx.fill();
        ctx.restore();
        ctx.save();
        ctx.strokeStyle = "rgba(15, 76, 129, 0.075)";
        ctx.lineWidth = 1 / this.camera.zoom;
        ctx.beginPath();
        for (let x = 0; x <= poster.width; x += 40) {
            ctx.moveTo(x, 0);
            ctx.lineTo(x, poster.height);
        }
        for (let y = 0; y <= poster.height; y += 40) {
            ctx.moveTo(0, y);
            ctx.lineTo(poster.width, y);
        }
        ctx.stroke();
        ctx.strokeStyle = "rgba(15, 76, 129, 0.20)";
        ctx.lineWidth = 2 / this.camera.zoom;
        this.roundRectPath(ctx, 1, 1, poster.width - 2, poster.height - 2, 18);
        ctx.stroke();
        ctx.restore();
        const visibleFragments = [];
        for (const id of this.order) {
            const fragment = this.getFragment(id);
            if (fragment && this.isFragmentVisible(fragment))
                visibleFragments.push(fragment);
        }
        this.visibleCount = visibleFragments.length;
        let textMs = 0;
        let svgMs = 0;
        for (const fragment of visibleFragments) {
            const prepareStart = performance.now();
            const layer = this.prepareLayer(fragment);
            const prepareMs = performance.now() - prepareStart;
            ctx.drawImage(layer.canvas, fragment.x, fragment.y, fragment.w, fragment.h);
            if (fragment.type === "text")
                textMs += prepareMs;
            else
                svgMs += prepareMs;
        }
        const selected = this.getSelected();
        if (selected && this.isFragmentVisible(selected)) {
            ctx.save();
            ctx.strokeStyle = "#f97316";
            ctx.lineWidth = 2.5 / this.camera.zoom;
            ctx.setLineDash([8 / this.camera.zoom, 5 / this.camera.zoom]);
            this.roundRectPath(ctx, selected.x - 5, selected.y - 5, selected.w + 10, selected.h + 10, 9);
            ctx.stroke();
            ctx.setLineDash([]);
            ctx.fillStyle = "#f97316";
            const handle = 5 / this.camera.zoom;
            for (const [hx, hy] of [[selected.x - 5, selected.y - 5], [selected.x + selected.w + 5, selected.y - 5], [selected.x - 5, selected.y + selected.h + 5], [selected.x + selected.w + 5, selected.y + selected.h + 5]]) {
                ctx.fillRect(hx - handle / 2, hy - handle / 2, handle, handle);
            }
            ctx.restore();
        }
        const totalMs = performance.now() - frameStart;
        const phases = {
            textMs: round(textMs, 3),
            svgMs: round(svgMs, 3),
            compositeMs: round(Math.max(0, totalMs - textMs - svgMs), 3),
            totalMs: round(totalMs, 3)
        };
        this.lastPhases = phases;
        this.updateStatus();
        const buffer = { width: this.canvas.width, height: this.canvas.height, pixels: this.canvas.width * this.canvas.height, scale: round(this.backingScale, 5) };
        const inputs = this.pendingInputs.splice(0, this.pendingInputs.length);
        if (inputs.length === 0) {
            this.pushDrawRecord({ at: performance.now(), frameAt: now, scenario: this.scenario, trigger, action: trigger, slow: false, phases, buffer, visibleCount: this.visibleCount });
        }
        else {
            for (const input of inputs) {
                const latencyMs = Math.max(0, now - input.inputAt);
                this.pushDrawRecord({
                    at: performance.now(),
                    frameAt: now,
                    scenario: this.scenario,
                    trigger: input.trigger,
                    action: input.action,
                    fragmentId: input.fragmentId,
                    fragmentType: input.fragmentType,
                    inputAt: input.inputAt,
                    latencyMs: round(latencyMs, 3),
                    slow: latencyMs > this.policy.thresholds.stutterLatencyMs,
                    phases,
                    buffer,
                    visibleCount: this.visibleCount
                });
            }
        }
        return phases;
    }
    pushDrawRecord(record) {
        this.drawSeq += 1;
        this.drawRecords.push({ id: this.drawSeq, ...record });
        const cap = this.policy?.thresholds.recordCaps.drawRecords ?? 1800;
        if (this.drawRecords.length > cap)
            this.drawRecords.splice(0, this.drawRecords.length - cap);
    }
    prepareLayer(fragment) {
        const layerScale = this.backingScale * this.camera.zoom;
        const key = layerScale.toFixed(4);
        let cache = this.layerCaches.get(fragment.id);
        if (!cache) {
            const canvas = document.createElement("canvas");
            const layerCtx = canvas.getContext("2d", { willReadFrequently: true });
            cache = { canvas, ctx: layerCtx, key: "" };
            this.layerCaches.set(fragment.id, cache);
        }
        if (cache.key !== key) {
            cache.key = key;
            cache.canvas.width = Math.max(1, Math.round(fragment.w * layerScale));
            cache.canvas.height = Math.max(1, Math.round(fragment.h * layerScale));
            const layerCtx = cache.ctx;
            layerCtx.setTransform(1, 0, 0, 1, 0, 0);
            layerCtx.clearRect(0, 0, cache.canvas.width, cache.canvas.height);
            layerCtx.setTransform(layerScale, 0, 0, layerScale, 0, 0);
            layerCtx.imageSmoothingEnabled = true;
            layerCtx.imageSmoothingQuality = "high";
            if (fragment.type === "text" && fragment.text)
                this.paintText(layerCtx, fragment);
            if (fragment.type === "svg" && fragment.svg)
                this.paintSvg(layerCtx, fragment);
        }
        return cache;
    }
    paintText(ctx, fragment) {
        const style = fragment.text;
        ctx.font = `${style.fontWeight} ${style.fontSize}px "${style.fontFamily}", "Noto Sans SC", "WenQuanYi Micro Hei", sans-serif`;
        ctx.fillStyle = style.color;
        ctx.textBaseline = "top";
        ctx.textAlign = style.align === "center" ? "center" : "left";
        const lines = this.wrapText(ctx, style.content, fragment.w, style.maxLines);
        const lineHeight = style.fontSize * style.lineHeight;
        let y = 0;
        for (const line of lines) {
            ctx.fillText(line, style.align === "center" ? fragment.w / 2 : 0, y);
            y += lineHeight;
        }
    }
    wrapText(ctx, content, maxWidth, maxLines) {
        const characters = Array.from(content);
        const lines = [];
        let current = "";
        for (const character of characters) {
            if (character === "\n") {
                lines.push(current);
                current = "";
                continue;
            }
            const candidate = current + character;
            if (current.length > 0 && ctx.measureText(candidate).width > maxWidth) {
                lines.push(current);
                current = character;
            }
            else {
                current = candidate;
            }
        }
        if (current.length > 0)
            lines.push(current);
        if (lines.length <= maxLines)
            return lines;
        const kept = lines.slice(0, maxLines);
        let last = kept[maxLines - 1] ?? "";
        while (last.length > 1 && ctx.measureText(`${last}…`).width > maxWidth) {
            last = Array.from(last).slice(0, -1).join("");
        }
        kept[maxLines - 1] = `${last}…`;
        return kept;
    }
    paintSvg(ctx, fragment) {
        const image = this.svgImages.get(fragment.id);
        if (image && image.complete && image.naturalWidth > 0) {
            ctx.drawImage(image, 0, 0, fragment.w, fragment.h);
        }
        else {
            ctx.fillStyle = "#cbd5e1";
            ctx.fillRect(0, 0, fragment.w, fragment.h);
        }
    }
    roundRectPath(ctx, x, y, width, height, radius) {
        const r = Math.min(radius, width / 2, height / 2);
        ctx.beginPath();
        ctx.moveTo(x + r, y);
        ctx.arcTo(x + width, y, x + width, y + height, r);
        ctx.arcTo(x + width, y + height, x, y + height, r);
        ctx.arcTo(x, y + height, x, y, r);
        ctx.arcTo(x, y, x + width, y, r);
        ctx.closePath();
    }
    assessOverallClarity() {
        let assessed = 0;
        let passed = 0;
        for (const id of this.order) {
            const fragment = this.getFragment(id);
            if (!fragment || !this.isFragmentVisible(fragment))
                continue;
            const metrics = this.assessFragmentClarity(fragment);
            if (metrics.applicable) {
                assessed += 1;
                if (metrics.pass)
                    passed += 1;
            }
        }
        return { assessed, passed, allPass: assessed === passed };
    }
    assessFragmentClarity(fragment) {
        const cache = this.layerCaches.get(fragment.id) ?? this.prepareLayer(fragment);
        const canvas = cache.canvas;
        const context = cache.ctx;
        const imageData = context.getImageData(0, 0, canvas.width, canvas.height);
        const { data, width, height } = imageData;
        const coverage = new Float32Array(width * height);
        let inkPixels = 0;
        for (let index = 0; index < width * height; index += 1) {
            const alpha = data[index * 4 + 3] / 255;
            coverage[index] = alpha;
            if (alpha > 0.09)
                inkPixels += 1;
        }
        let strongGradientSum = 0;
        let strongGradientCount = 0;
        for (let y = 1; y < height - 1; y += 1) {
            for (let x = 1; x < width - 1; x += 1) {
                const index = y * width + x;
                const gradientX = (coverage[index + 1] - coverage[index - 1]) / 2;
                const gradientY = (coverage[index + width] - coverage[index - width]) / 2;
                const gradient = Math.hypot(gradientX, gradientY);
                if (gradient > 0.18) {
                    strongGradientSum += gradient;
                    strongGradientCount += 1;
                }
            }
        }
        const meanGradient = strongGradientCount > 0 ? strongGradientSum / strongGradientCount : 0;
        const edgeContrast = round(Math.min(1, meanGradient), 4);
        const edgeTransitionPx = strongGradientCount > 0 ? round(1 / Math.max(0.12, meanGradient), 2) : 99;
        const inkCoverage = round(inkPixels / (width * height), 5);
        const effectiveScale = round(canvas.width / fragment.w, 3);
        const fontSize = fragment.text?.fontSize;
        const lineWidthCss = fragment.svg ? round((fragment.svg.strokeWidth * Math.min(fragment.w, fragment.h)) / 100, 3) : undefined;
        const minText = this.policy?.thresholds.minReadableTextCssPx ?? 12;
        const minLine = this.policy?.thresholds.minVisibleLineWidthCssPx ?? 1.25;
        const maxTransition = this.policy?.thresholds.clarityEdgeTransitionPxMax ?? 2.25;
        const minContrast = this.policy?.thresholds.clarityEdgeContrastMin ?? 0.18;
        const applicable = fragment.type === "text" ? (fontSize ?? 0) >= minText : (lineWidthCss ?? 0) >= minLine;
        const reasons = [];
        if (inkCoverage <= 0.002)
            reasons.push("ink-coverage-too-low");
        if (edgeContrast < minContrast)
            reasons.push("edge-contrast-low");
        if (edgeTransitionPx > maxTransition)
            reasons.push("edge-transition-too-wide");
        const score = round(Math.max(0, Math.min(1, inkCoverage * 8 + edgeContrast * 0.7 + Math.max(0, 1 - edgeTransitionPx / (maxTransition * 2)) * 0.3)), 4);
        return {
            id: fragment.id,
            type: fragment.type,
            applicable,
            cssFontSize: fontSize,
            lineWidthCss,
            effectiveScale,
            inkCoverage,
            edgeContrast,
            edgeTransitionPx,
            score,
            pass: applicable ? reasons.length === 0 : true,
            reasons
        };
    }
    hashLayer(fragment) {
        const cache = this.layerCaches.get(fragment.id);
        if (!cache)
            return null;
        const hashCanvas = this.fingerprintCanvas;
        hashCanvas.width = 32;
        hashCanvas.height = 32;
        const context = hashCanvas.getContext("2d", { willReadFrequently: true });
        context.clearRect(0, 0, 32, 32);
        context.drawImage(cache.canvas, 0, 0, 32, 32);
        const data = context.getImageData(0, 0, 32, 32).data;
        let hash = 0x811c9dc5;
        for (let index = 0; index < data.length; index += 1) {
            hash ^= data[index];
            hash = Math.imul(hash, 0x01000193) >>> 0;
        }
        return hash.toString(16).padStart(8, "0");
    }
    updateZoomButtons() {
        this.toolbar.querySelectorAll("button[data-zoom]").forEach((button) => {
            const value = Number(button.dataset.zoom);
            button.classList.toggle("active", Math.abs(value - this.camera.zoom) < 0.001);
        });
        this.statusZoom.textContent = `缩放 ${Math.round(this.camera.zoom * 100)}%`;
    }
    updateStatus() {
        if (!this.policy)
            return;
        this.updateZoomButtons();
        this.statusDpr.textContent = `DPR ${this.dpr}`;
        this.statusBuffer.textContent = `缓冲 ${this.canvas.width}×${this.canvas.height} (${(this.canvas.width * this.canvas.height / 1_000_000).toFixed(2)}MP)`;
        this.statusVisible.textContent = `可见 ${this.visibleCount}/${this.doc?.fragments.length ?? 0}`;
        const selected = this.getSelected();
        this.statusSelected.textContent = selected ? `已选 ${selected.id} · ${selected.type}` : "未选择片段";
        this.statusFrame.textContent = `last draw ${this.lastPhases.totalMs.toFixed(2)}ms`;
    }
    updateLedgerPanel() {
        const latest = this.bufferAccounts[this.bufferAccounts.length - 1];
        if (!latest)
            return;
        this.ledgerLatest.textContent = `${latest.reason}/${latest.trigger}\n${latest.width}×${latest.height} = ${latest.pixels}px; ratio viewport=${latest.bufferToViewportCssRatio}; stage=${latest.bufferToStageCssRatio}; budget=${latest.withinBudget ? "OK" : "BREACH"}; zoom=${latest.zoom}`;
        this.ledgerList.textContent = this.bufferAccounts
            .slice(-8)
            .reverse()
            .map((account) => `#${String(account.seq).padStart(3, "0")} ${account.at.toFixed(0)}ms ${account.reason.padEnd(16)} ${account.width}x${account.height} ${account.pixels}px r=${account.bufferToViewportCssRatio} ${account.withinBudget ? "OK" : "BREACH"}`)
            .join("\n");
    }
}
const posterLab = new PosterLab();
window.__posterLab = posterLab;
void posterLab.start();
