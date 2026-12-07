# Vendor Tk Runtime

This directory is an optional, root-free fallback for environments where the
system `python3-tk` package is not installed. It contains runtime files
extracted from Ubuntu 26.04 packages:

- `python3.14-tk` / `python3-tk`: Python 3.14 `tkinter` package and `_tkinter` extension.
- `libtcl8.6`, `libtk8.6`, `tcl8.6`, `tk8.6`: Tcl/Tk 8.6 runtime and scripts.
- X11/font dependencies such as `libxft2`, `libxrender1`, `libxext6`, `libx11-6`,
  `libfontconfig1`, `libfreetype6`, `libpng16-16t64`, `libbrotli1` and `libuuid1`.
- `xdg-data/fonts/wqy-microhei.ttc`: WenQuanYi Micro Hei Chinese font from
  `fonts-wqy-microhei`.

These binary/runtime components remain under their original upstream and Ubuntu
package licenses. The preferred installation path on Ubuntu/WSL is still:

```bash
sudo apt-get update
sudo apt-get install -y python3-tk
```

`scripts/bootstrap_vendor_tk.sh` can regenerate this fallback from Ubuntu
packages. `handover_diagnosis/tk_bootstrap.py` uses the vendor directory only
when `import tkinter` fails with the system interpreter.
