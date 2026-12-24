"""开发运行入口（PyInstaller 也以此为打包入口，保证包内相对导入正常）。"""

from mailclient.main import main

if __name__ == "__main__":
    raise SystemExit(main())
