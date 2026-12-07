"""顶层启动入口：python run.py 即可启动本地 Flask 服务。"""

from dns_cutover.app import main

if __name__ == "__main__":
    main()
