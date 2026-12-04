# 文献材料库（zhnyknowappli）

面向论文、报告和其他文档的材料系统，不绑定某一个学科。本机以程序窗口打开；需要时，同一服务也可以让其他设备用浏览器访问。

当前实现见 [docs/DESIGN.md](docs/DESIGN.md) 和 [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md)。行为以这两份文档为准。改了可见行为或技术约定，要在同一次改动里更新文档。

## 启动

```bash
pip install -r requirements.txt
cd web
npm install
npm run build
cd ..
python -m app
```

双击 `启动客户端.bat` 会打开桌面窗口，不先进入系统浏览器，也不用账号密码。第一次启动会把 `docmaterrial/` 里的 PDF 解析并发布，之后再打开不会重复发布。需要看启动日志时用 `python -m app`。

提问按原句检索，不套用某一学科的中英词表。材料包里的「生成报告草稿」只汇编已经收集的摘录和来源。文献库里的「导出 EndNote」只交出当前已发布文献的题名、作者、年份和标签。文献库按类别、材料和关键词排成紧凑列表，可在列表里查找。类别和方向由人填写。

只启动服务、不打开窗口：

```bash
python -m app --no-window
```

默认地址是 http://127.0.0.1:8765。要让其他设备访问，设置 HOST=0.0.0.0，对方用浏览器打开这台机器的地址。需要登录时再设置 AUTH_REQUIRED=1。

单独导入一个目录、且不发布：

```bash
python -m app.import_folder docmaterrial
```

## 自检

```bash
python scripts/selfcheck.py
```

## 数据

运行数据在 `data/`：数据库、原文和会话密钥。换机器时复制整个目录再启动。`docmaterrial/` 里的种子 PDF 不进入 Git。

## 文档怎么一起改

1. 改了用户能感知的行为、数据对象或发布方式时，更新 `docs/DESIGN.md`。
2. 改了需求验收、技术选择、模块边界或边界情况时，更新 `docs/DEVELOPMENT.md`，并在变更记录加一行。
3. 实现状态以 `docs/DEVELOPMENT.md` 的「当前实现状态」为准。
