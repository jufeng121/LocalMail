# LocalMail · 多账户邮件客户端

## [下载发行版](https://github.com/jufeng121/LocalMail/releases/latest)

选择 **LocalMail-Windows.zip**。完整解压，保留 _internal 文件夹，打开 LocalMail.exe。点「添加账户」，选择服务商并输入邮箱地址。按提示使用邮箱授权码或完成 OAuth 授权，等待首次同步。请勿分享本机缓存或授权信息。

Windows 桌面邮件客户端，采用 Python 和 PySide6。提供 QQ、163、Gmail 和 Outlook 的账户预设，支持统一收件箱、搜索、撰写和同步。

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
