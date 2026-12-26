# LocalMail · 多账户邮件客户端

[YizFFeng](https://github.com/YizFFeng)　/　[实用工具](https://github.com/YizFFeng#实用工具) · [仅限非商业使用](LICENSE)

在一个收件箱里管理多个邮箱，统一搜索、撰写和同步邮件。内置 QQ、163、Gmail 和 Outlook 账户预设，使用 Python 与 PySide6 开发。

[Windows 发行说明与下载](https://github.com/YizFFeng/LocalMail/releases/latest) · [本地开发](#开发) · [测试与打包](#测试与打包)

> **分发提醒**　v1.0.0 包含 Qt Virtual Keyboard，分发前须核实 GPLv3 或商业授权。在确认前请勿转发该压缩包。

## 首次使用

1. 完整解压 `LocalMail-Windows.zip`，保留 `_internal` 文件夹，运行 `LocalMail.exe`。
2. 点「添加账户」，选择服务商并输入邮箱地址。按提示使用邮箱授权码或完成 OAuth 授权，等待首次同步。
3. 反馈问题时请隐去邮件内容和账号信息。请勿上传本地缓存、授权码或令牌。

## 开发

在 Python 3.10 或以上版本的虚拟环境中，从项目根目录运行以下命令。开发时使用独立的本地配置目录。

~~~powershell
python -m pip install -r requirements.txt
$env:LOCALMAIL_HOME = Join-Path $PWD ".dev-mail"
python run.py
~~~

## 测试与打包

~~~powershell
python -m pip install pytest pyinstaller
python -m pytest -m "not network"
python -m PyInstaller --noconfirm LocalMail.spec
~~~

打包后保留整个 dist/LocalMail 文件夹。使用测试账户进行调试。授权码与 OAuth 状态由系统凭据管理器保存，应用配置、邮件缓存、附件和日志应留在本机。仓库中的邮件测试使用示例地址。

## 许可与第三方组件

**© 2026 [jufeng121](https://github.com/YizFFeng) · [Personal NC-SA 1.0](LICENSE) · 未经书面许可禁止商用**

原创部分可免费用于非商业用途，允许学习、修改和免费分享。分发改版须保留署名、标明修改、公开完整对应源码并沿用相同许可。商业授权可通过本仓库联系作者。

Non-commercial use only. Credit the author, identify changes and publish corresponding source under the same terms when sharing modifications.

PySide6、Qt 各模块及插件适用各自的 LGPL、GPL 或商业许可。v1.0.0 包含 Qt Virtual Keyboard，分发前须另行核实 GPLv3 或商业授权。此许可不限制对第三方库依法进行的替换、调试或逆向工程。keyring 和 MSAL 适用 MIT。
