# 本机 Tcl/Tk 共享库未安装到系统目录（无 sudo 权限），
# 已通过 apt-get download + dpkg-deb -x 解压到本地前缀。
# 使用界面前执行： source env.sh
_TK_LOCAL=/home/liang/.local/tklocal/usr
export LD_LIBRARY_PATH="${_TK_LOCAL}/lib/x86_64-linux-gnu:${LD_LIBRARY_PATH}"
export TCL_LIBRARY="${_TK_LOCAL}/share/tcltk/tcl8.6"
export TK_LIBRARY="${_TK_LOCAL}/share/tcltk/tk8.6"
