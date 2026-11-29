from __future__ import annotations

import os
import ctypes
import unittest


def _ensure_tk_environment() -> None:
    prefix = "/home/liang/.feedback/tkprefix"
    lib = os.path.join(prefix, "usr", "lib", "x86_64-linux-gnu")
    if os.path.isdir(lib):
        current = os.environ.get("LD_LIBRARY_PATH", "")
        if lib not in current.split(":"):
            os.environ["LD_LIBRARY_PATH"] = lib + (":" + current if current else "")
        os.environ.setdefault("TCL_LIBRARY", os.path.join(prefix, "usr", "share", "tcltk", "tcl8.6"))
        os.environ.setdefault("TK_LIBRARY", os.path.join(prefix, "usr", "share", "tcltk", "tk8.6"))
        for name in ("libXft.so.2", "libXss.so.1", "libtcl8.6.so", "libtk8.6.so"):
            try:
                ctypes.CDLL(os.path.join(lib, name), mode=ctypes.RTLD_GLOBAL)
            except OSError:
                pass


class UiSmokeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        _ensure_tk_environment()
        try:
            import tkinter as tk
        except Exception as exc:
            raise unittest.SkipTest(f"tkinter 不可用：{exc}")
        if not os.environ.get("DISPLAY"):
            raise unittest.SkipTest("无 DISPLAY")
        try:
            cls.root = tk.Tk()
        except Exception as exc:
            raise unittest.SkipTest(f"无法创建 Tk 窗口：{exc}")

    @classmethod
    def tearDownClass(cls) -> None:
        if hasattr(cls, "root"):
            cls.root.destroy()

    def test_startup_view_switch_and_selection(self) -> None:
        from ceramic_workbench.ui import WorkbenchApp

        self.root.withdraw()
        app = WorkbenchApp(self.root)
        self.root.update_idletasks()
        self.root.update()
        self.assertEqual(len(app.tree.get_children()), 6)
        for label in ("暖光原始图", "反光检测与残余标记", "釉色分区掩码", "统一取色图"):
            app.view_var.set(label)
            app._draw_canvas()
            self.root.update()
        app._select_region(2)
        self.root.update()
        self.assertEqual(app._selected_region, 2)
        self.assertIn("ΔE00", app.detail_text.get("1.0", "end"))


if __name__ == "__main__":
    unittest.main()

