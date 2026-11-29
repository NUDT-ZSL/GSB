from __future__ import annotations

import ctypes
import os
import sys
from pathlib import Path
from typing import Any


def _prepare_bundled_tk() -> None:
    repo_root = Path(__file__).resolve().parent.parent
    library_dir = repo_root / ".local" / "tk" / "usr" / "lib" / "x86_64-linux-gnu"
    tcl_dir = repo_root / ".local" / "tk" / "usr" / "share" / "tcltk" / "tcl8.6"
    tk_dir = repo_root / ".local" / "tk" / "usr" / "share" / "tcltk" / "tk8.6"
    if not library_dir.exists():
        return
    for name in ("libXft.so.2", "libtcl8.6.so", "libtk8.6.so"):
        path = library_dir / name
        if path.exists():
            try:
                ctypes.CDLL(str(path), mode=ctypes.RTLD_GLOBAL)
            except OSError:
                pass
    os.environ.setdefault("TCL_LIBRARY", str(tcl_dir))
    os.environ.setdefault("TK_LIBRARY", str(tk_dir))


def run_diagnostics(project: dict[str, Any], result: dict[str, Any]) -> int:
    _prepare_bundled_tk()
    try:
        import tkinter as tk
        from tkinter import ttk
    except Exception as exc:  # pragma: no cover - depends on host GUI packages
        print(
            "Tk 诊断视图不可用。请安装 python3-tk、tk8.6 与 Tk 运行库后重试："
            f"\n  {exc}",
            file=sys.stderr,
        )
        print("无头验证仍可运行：python3 main.py demo", file=sys.stderr)
        return 2

    try:
        root = tk.Tk()
    except Exception as exc:  # pragma: no cover - depends on display availability
        print(f"无法打开 Tk 窗口（可能是 DISPLAY 不可用）：{exc}", file=sys.stderr)
        return 2

    app = GuideDiagnostics(root, tk, ttk, project, result)
    app.run()
    return 0


class GuideDiagnostics:
    def __init__(
        self,
        root: Any,
        tk: Any,
        ttk: Any,
        project: dict[str, Any],
        result: dict[str, Any],
    ) -> None:
        self.root = root
        self.tk = tk
        self.ttk = ttk
        self.project = project
        self.result = result
        self.frames = result["frames"]
        self.timeline = result["timeline"]
        self.current = 0
        self.root.title("手语导览 · 帧姿态 / 字幕 / 热区同步诊断")
        self.root.geometry("1240x760")

        controls = ttk.Frame(root, padding=(10, 8))
        controls.pack(fill="x")
        ttk.Button(controls, text="上一帧", command=lambda: self.step(-1)).pack(side="left")
        ttk.Button(controls, text="下一帧", command=lambda: self.step(1)).pack(side="left", padx=(6, 12))
        self.frame_var = tk.IntVar(value=0)
        self.slider = ttk.Scale(
            controls,
            from_=0,
            to=max(0, len(self.frames) - 1),
            variable=self.frame_var,
            command=self._on_slide,
        )
        self.slider.pack(side="left", fill="x", expand=True)
        self.frame_label = ttk.Label(controls, width=20)
        self.frame_label.pack(side="left", padx=(12, 0))

        content = ttk.Frame(root, padding=(10, 0, 10, 10))
        content.pack(fill="both", expand=True)
        self.canvas = tk.Canvas(content, background="#f7f4ec", highlightthickness=0)
        self.canvas.pack(side="left", fill="both", expand=True)
        self.inspector = tk.Text(content, width=46, wrap="word", font=("TkFixedFont", 10))
        self.inspector.pack(side="right", fill="y", padx=(10, 0))
        self.inspector.configure(state="disabled")

        self.root.bind("<Left>", lambda _event: self.step(-1))
        self.root.bind("<Right>", lambda _event: self.step(1))
        self.root.bind("<Prior>", lambda _event: self.step(-30))
        self.root.bind("<Next>", lambda _event: self.step(30))
        self.render()

    def run(self) -> None:
        self.root.mainloop()

    def step(self, amount: int) -> None:
        self.current = min(max(0, self.current + amount), len(self.frames) - 1)
        self.frame_var.set(self.current)
        self.render()

    def _on_slide(self, value: str) -> None:
        self.current = min(max(0, int(round(float(value)))), len(self.frames) - 1)
        self.render()

    def render(self) -> None:
        frame = self.frames[self.current]
        self.frame_label.configure(
            text=f"帧 {self.current:04d}/{len(self.frames)-1:04d}  {frame['time_seconds']:.3f}s"
        )
        self._draw_scene(frame)
        self._draw_inspector(frame)

    def _draw_scene(self, frame: dict[str, Any]) -> None:
        canvas = self.canvas
        canvas.delete("all")
        width = max(600, canvas.winfo_width())
        height = max(500, canvas.winfo_height())
        margin = 42
        x_min, x_max = -0.95, 0.95
        y_min, y_max = -0.55, 1.08

        def project_point(position: list[float]) -> tuple[float, float]:
            x = margin + (position[0] - x_min) / (x_max - x_min) * (width - 2 * margin)
            y = height - margin - (position[1] - y_min) / (y_max - y_min) * (height - 2 * margin)
            return x, y

        canvas.create_rectangle(0, 0, width, height, fill="#f7f4ec", outline="")
        for x in [value / 10.0 for value in range(-8, 9, 2)]:
            px, _ = project_point([x, 0.0, 0.0])
            canvas.create_line(px, margin, px, height - margin, fill="#e6e0d2")
            canvas.create_text(px, height - margin + 14, text=f"{x:.1f}", fill="#8a806d", font=("TkDefaultFont", 8))
        for y in [value / 10.0 for value in range(-4, 11, 2)]:
            _, py = project_point([0.0, y, 0.0])
            canvas.create_line(margin, py, width - margin, py, fill="#e6e0d2")
            canvas.create_text(margin - 18, py, text=f"{y:.1f}", fill="#8a806d", font=("TkDefaultFont", 8))

        for collider in self.project["colliders"]:
            owner = collider["owner"]
            if owner == "world":
                center = collider["local_center"]
            else:
                center = frame["joint_world_positions"][owner]
                center = [
                    center[index] + collider["local_center"][index] for index in range(3)
                ]
            half = collider["half_extents"]
            left, top = project_point([center[0] - half[0], center[1] + half[1], center[2]])
            right, bottom = project_point([center[0] + half[0], center[1] - half[1], center[2]])
            color = "#c8a96b" if collider["kind"] == "board" else "#9cb7a5"
            canvas.create_rectangle(
                left,
                top,
                right,
                bottom,
                outline=color,
                dash=(5, 4),
                width=2,
            )
            canvas.create_text(
                left + 6,
                top + 10,
                anchor="w",
                text=f"{collider['id']}  z={center[2]:.2f}",
                fill=color,
                font=("TkDefaultFont", 9, "bold"),
            )

        parent_of = {joint["name"]: joint.get("parent") for joint in self.project["skeleton"]["joints"]}
        for joint_name, parent in parent_of.items():
            if parent is None:
                continue
            p1 = project_point(frame["joint_world_positions"][parent])
            p2 = project_point(frame["joint_world_positions"][joint_name])
            color = "#2d71a8" if joint_name.startswith("left") else "#a84b52"
            canvas.create_line(*p1, *p2, fill=color, width=5, smooth=True)
        for joint_name, position in frame["joint_world_positions"].items():
            px, py = project_point(position)
            color = "#2d71a8" if joint_name.startswith("left") else "#a84b52"
            if joint_name in {"spine", "chest", "neck", "head", "pelvis"}:
                color = "#5d5145"
            canvas.create_oval(px - 4, py - 4, px + 4, py + 4, fill=color, outline="white")

        for hand_name, position in frame["hands"].items():
            px, py = project_point(position)
            canvas.create_oval(px - 9, py - 9, px + 9, py + 9, outline="#111111", width=2)
            canvas.create_text(px + 12, py - 11, anchor="w", text=f"{hand_name} z={position[2]:.2f}", fill="#4d463b")

        for hotspot in self.project.get("hotspots", []):
            points = []
            for normalized_x, normalized_y in hotspot["polygon"]:
                points.extend(
                    [
                        margin + normalized_x * (width - 2 * margin),
                        margin + (1.0 - normalized_y) * (height - 2 * margin),
                    ]
                )
            active = frame["hotspot_states"].get(hotspot["id"], False)
            canvas.create_polygon(
                points,
                outline="#177245" if active else "#8b8b8b",
                fill="#8fd4ad" if active else "",
                stipple="gray25" if active else "",
                width=3 if active else 1,
            )
            cx = sum(points[0::2]) / max(1, len(points) // 2)
            cy = sum(points[1::2]) / max(1, len(points) // 2)
            canvas.create_text(
                cx,
                cy,
                text=f"{hotspot['id']} {'ACTIVE' if active else 'idle'}",
                fill="#0f5132" if active else "#666666",
                font=("TkDefaultFont", 9, "bold"),
            )

        subtitle = frame["subtitle"]
        subtitle_text = ""
        if subtitle["active"]:
            event = next(
                item for item in self.timeline["subtitle_events"] if item["event_id"] == subtitle["event_id"]
            )
            subtitle_text = f"{subtitle['event_id']}  {event['text']}"
        else:
            subtitle_text = f"{subtitle['event_id'] or '—'}  （本帧无字幕）"
        canvas.create_rectangle(margin, height - 34, width - margin, height - 8, fill="#1f2933", outline="")
        canvas.create_text(
            width / 2,
            height - 21,
            text=subtitle_text,
            fill="#ffffff",
            font=("TkDefaultFont", 12, "bold"),
        )

    def _draw_inspector(self, frame: dict[str, Any]) -> None:
        segment = frame["segment"]
        lines = [
            f"帧 {frame['frame']}   版本 v{self.result['project_version']}",
            f"段落：{segment['kind']} / {segment['sentence_id']}",
            f"归属：{segment['owner_sentence_id']}",
            "",
            f"字幕：{frame['subtitle']['event_id'] or '无'}",
            "热区：" + (", ".join(frame["hotspots_active"]) or "无"),
            "",
            "穿插（按穿透深度排序）：",
        ]
        if frame["collisions"]:
            for collision in frame["collisions"]:
                marker = "主因" if collision["primary"] else f"#{collision['rank']}"
                lines.append(
                    f"  {marker} {collision['hand']} ↔ {collision['collider_id']}  "
                    f"{collision['depth']:.4f}"
                )
        else:
            lines.append("  无")
        lines.extend(["", "越界："])
        if frame["reach_violations"]:
            for violation in frame["reach_violations"]:
                lines.append(
                    f"  {violation['cause']} / {violation['joint']} / "
                    f"{violation['constraint']} +{violation['excess']:.4f}"
                )
        else:
            lines.append("  无")
        lines.extend(["", "旋转归一化误差："])
        lines.append(f"  {frame['max_rotation_norm_error']:.3e}")
        lines.extend(["", "增量来源："])
        provenance = self.result.get("provenance", [])
        lines.append(f"  {provenance[frame['frame']] if frame['frame'] < len(provenance) else 'full'}")
        lines.extend(["", "快捷键：←/→ 单帧，PgUp/PgDn 30 帧"])

        self.inspector.configure(state="normal")
        self.inspector.delete("1.0", "end")
        self.inspector.insert("1.0", "\n".join(lines))
        self.inspector.configure(state="disabled")

