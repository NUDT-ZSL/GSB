"""诊断视图：同一相机视角叠加着色、轮廓、遮挡关系与不一致高亮（tkinter）."""
from __future__ import annotations

import tkinter as tk

import numpy as np

from .pipeline import PipelineResult


def ppm_bytes(img: np.ndarray) -> bytes:
    arr = (np.clip(img, 0.0, 1.0) * 255.0 + 0.5).astype(np.uint8)
    h, w = arr.shape[:2]
    return f"P6 {w} {h} 255\n".encode() + arr.tobytes()


class DiagView:
    def __init__(self, result: PipelineResult, step: int = 0):
        self.result = result
        self.step = step
        self.organ_filter = None
        self.root = tk.Tk()
        self.root.title("器官可见性与轮廓诊断视图")
        self.show_contour = tk.BooleanVar(value=True)
        self.show_occlusion = tk.BooleanVar(value=False)
        self.show_inconsistency = tk.BooleanVar(value=True)
        self.scale = 2
        res = result.sample.resolution
        self.canvas = tk.Canvas(self.root, width=res * self.scale,
                                height=res * self.scale, bg="black")
        self.canvas.grid(row=0, column=0, columnspan=8)

        tk.Button(self.root, text="上一步",
                  command=lambda: self.set_step(self.step - 1)).grid(row=1, column=0)
        tk.Button(self.root, text="下一步",
                  command=lambda: self.set_step(self.step + 1)).grid(row=1, column=1)
        self.step_label = tk.Label(self.root, text="")
        self.step_label.grid(row=1, column=2)
        tk.Label(self.root, text="器官编号:").grid(row=1, column=3)
        self.organ_var = tk.StringVar(value="")
        ent = tk.Entry(self.root, textvariable=self.organ_var, width=5)
        ent.grid(row=1, column=4)
        ent.bind("<Return>", lambda _e: self.on_organ())
        tk.Checkbutton(self.root, text="轮廓线", variable=self.show_contour,
                       command=self.redraw).grid(row=1, column=5)
        tk.Checkbutton(self.root, text="遮挡着色", variable=self.show_occlusion,
                       command=self.redraw).grid(row=1, column=6)
        tk.Checkbutton(self.root, text="不一致高亮", variable=self.show_inconsistency,
                       command=self.redraw).grid(row=1, column=7)
        self.info = tk.Label(self.root, text="", justify=tk.LEFT, anchor="w")
        self.info.grid(row=2, column=0, columnspan=8, sticky="w")
        self.root.bind("<Left>", lambda _e: self.set_step(self.step - 1))
        self.root.bind("<Right>", lambda _e: self.set_step(self.step + 1))
        self.photo = None

    def on_organ(self):
        text = self.organ_var.get().strip()
        self.organ_filter = int(text) if text else None
        self.redraw()

    def set_step(self, i: int):
        n = len(self.result.steps)
        self.step = max(0, min(n - 1, i))
        self.redraw()

    def base_image(self, sr) -> np.ndarray:
        if self.organ_filter is not None and self.organ_filter in sr.renders:
            return sr.renders[self.organ_filter].color.copy()
        img = sr.comp.image.copy()
        if self.show_occlusion.get():
            stack = np.zeros(img.shape[:2], dtype=np.int64)
            for r in sr.renders.values():
                stack += r.mask.astype(np.int64)
            hot = np.clip(stack - 1, 0, 3) / 3.0
            img = img * (1.0 - 0.6 * hot[..., None])
            img[..., 0] += 0.6 * hot
        if self.show_inconsistency.get():
            marked = set()
            for x in self.result.inconsistencies:
                marked.add(x.organ_a)
                marked.add(x.organ_b)
            if marked:
                mask = np.isin(sr.comp.organ_id, list(marked))
                img[mask] = 0.4 * img[mask] + np.array([0.6, 0.0, 0.6])
        return img

    def redraw(self):
        sr = self.result.steps[self.step]
        img = self.base_image(sr)
        self.photo = tk.PhotoImage(data=ppm_bytes(img))
        if self.scale > 1:
            self.photo = self.photo.zoom(self.scale)
        self.canvas.delete("all")
        self.canvas.create_image(0, 0, anchor="nw", image=self.photo)
        s = self.scale
        if self.show_contour.get():
            contours = sr.contours
            if self.organ_filter is not None:
                contours = {k: v for k, v in contours.items()
                            if k == self.organ_filter}
            for oid, cr in sorted(contours.items()):
                for loop in cr.loops:
                    px, py, _ = sr.camera.project(loop)
                    coords = [float(v) * s for v in np.stack([px, py], axis=1).ravel()]
                    self.canvas.create_line(*coords, fill="#ff2222", width=2)
                for chain in cr.broken:
                    px, py, _ = sr.camera.project(chain)
                    coords = [float(v) * s for v in np.stack([px, py], axis=1).ravel()]
                    self.canvas.create_line(*coords, fill="#3377ff", width=2)
                for g0, g1 in cr.gaps:
                    px, py, _ = sr.camera.project(np.array([g0, g1]))
                    self.canvas.create_line(px[0] * s, py[0] * s, px[1] * s,
                                            py[1] * s, fill="#22dd22", width=2,
                                            dash=(4, 2))
        d = sr.diff
        self.step_label.config(text=f"步骤 {sr.index}: {sr.name}")
        lines = [f"应可见: {sorted(d.expected)}  实际: {sorted(d.actual)}"]
        lines += [f"缺失 器官 {o}: {r}" for o, r in d.missing]
        lines += [f"多余 器官 {o}: {r}" for o, r in d.extra]
        lines += [f"不一致[{x.kind}] {x.organ_a}-{x.organ_b}: {x.evidence}"
                  for x in self.result.inconsistencies]
        self.info.config(text="\n".join(lines))

    def run(self):
        self.redraw()
        self.root.mainloop()


def run_view(result: PipelineResult, step: int = 0):
    DiagView(result, step).run()
